"""설정 로더가 TOML에 명시된 작업자 경로·추론·자원·공개 설정을 읽고 검증하며, 작업자를 준비하거나 시작하지 않습니다."""

from dataclasses import dataclass, field, fields
from itertools import combinations
import math
import re
from pathlib import Path
import tomllib
from urllib.parse import urlsplit


@dataclass(frozen=True)
class WorkerPaths:
    """WorkerPaths는 설정 파일 기준으로 해석된 체크아웃·비공개 상태·공개 출력 경로를 담으며, 세 디렉터리 트리는 서로 겹치지 않습니다."""

    checkout_dir: Path
    state_dir: Path
    public_dir: Path


@dataclass(frozen=True)
class InferenceSettings:
    """InferenceSettings는 공급자·모델·리비전과 추론 모드를 담고, 외부 모드에는 URL을, 관리 모드에는 실행 파일·모델·로그 경로를 담습니다."""

    mode: str
    provider: str
    model: str
    revision: str
    url: str | None
    binary: Path | None
    models_dir: Path | None
    log_dir: Path | None
    startup_idle_seconds: float = 120
    startup_restarts: int = 1


@dataclass(frozen=True)
class ResourceSettings:
    """ResourceSettings는 플랫폼·최소 가용 메모리·CPU별 최대 부하를 담으며, 설정 로더는 실제 호스트 자원을 측정하지 않습니다."""

    platform: str
    min_available_bytes: int
    max_load_per_cpu: int | float


@dataclass(frozen=True)
class PublicationSettings:
    """PublicationSettings는 디렉터리·Drive 또는 명시적인 이전 GitHub 공개 설정을 담으며, 명령 전송이나 원격 준비 상태를 확인하지 않습니다."""

    mode: str
    repository: str | None
    workflow: str | None
    remote: str | None
    folder_id: str | None = None
    file_id: str | None = None


@dataclass(frozen=True)
class DeploymentSettings:
    """선택적인 Drive 변경 알림의 GitHub 저장소와 Pages 워크플로를 지정합니다."""

    repository: str
    workflow: str


@dataclass(frozen=True)
class RetentionSettings:
    """RetentionSettings는 메뉴·번역·복구본·로그 및 생성 데이터의 유한 보관 한도를 담습니다."""

    history_days: int = 30
    cache_unused_days: int = 180
    cache_max_entries: int = 5000
    cache_max_bytes: int = 16777216
    keep_releases: int = 10
    log_days: int = 14
    log_max_bytes: int = 10485760
    backup_days: int = 14
    max_bundle_bytes: int = 8388608
    max_storage_bytes: int = 268435456


@dataclass(frozen=True)
class WorkerConfig:
    """WorkerConfig는 검증된 경로·추론·자원·공개 설정을 묶으며, 엔드포인트나 모델의 실행 준비 상태를 보장하지 않습니다."""

    paths: WorkerPaths
    inference: InferenceSettings
    resources: ResourceSettings
    publication: PublicationSettings
    retention: RetentionSettings = field(default_factory=RetentionSettings)
    deployment: DeploymentSettings | None = None


def _read_toml(config_path: Path) -> dict:
    try:
        content = config_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f"Cannot read worker config {config_path}: {error}") from error
    try:
        return tomllib.loads(content)
    except tomllib.TOMLDecodeError as error:
        raise ValueError(f"Worker config {config_path} has invalid TOML: {error}") from error


def _require_keys(values: dict, names: tuple[str, ...], config_path: Path, section: str,
                  optional: tuple[str, ...] = ()) -> None:
    missing = set(names) - set(values)
    unknown = set(values) - set(names) - set(optional)
    if missing or unknown:
        details = []
        if missing:
            details.append("missing keys: " + ", ".join(sorted(missing)))
        if unknown:
            details.append("unknown keys/tables: " + ", ".join(sorted(unknown)))
        raise ValueError(f"Worker config {config_path}, {section}: {'; '.join(details)}")


def _require_table(value: object, name: str, config_path: Path) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"Worker config {config_path}: {name} must be a [{name}] table")
    return value


def _require_string(values: dict, name: str, config_path: Path, section: str) -> str:
    value = values[name]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Worker config {config_path}: {section}.{name} must be a nonempty string")
    return value


def _resolve_path(value: str, config_path: Path, name: str, kind: str) -> Path:
    try:
        path = Path(value)
        if not path.is_absolute():
            path = config_path.parent / path
        path = path.resolve()
        correct_kind = path.is_dir if kind == "directory" else path.is_file
        if path.exists() and not correct_kind():
            raise ValueError(f"{name} must be a {kind}, but {path} is an existing wrong-kind path")
    except (OSError, RuntimeError, ValueError) as error:
        raise ValueError(f"Worker config {config_path}: invalid {name}: {error}") from error
    return path


def _overlap(left: Path, right: Path) -> bool:
    return left == right or left in right.parents or right in left.parents


def _parse_paths(value: object, config_path: Path) -> WorkerPaths:
    values = _require_table(value, "paths", config_path)
    names = ("checkout_dir", "state_dir", "public_dir")
    _require_keys(values, names, config_path, "[paths]")
    resolved = {
        name: _resolve_path(_require_string(values, name, config_path, "paths"), config_path, f"paths.{name}", "directory")
        for name in names
    }
    for first, second in combinations(names, 2):
        left, right = resolved[first], resolved[second]
        if _overlap(left, right):
            raise ValueError(
                f"Worker config {config_path}: paths.{first} ({left}) and paths.{second} "
                f"({right}) overlap; choose disjoint directory trees"
            )
    return WorkerPaths(**resolved)


def load_worker_paths(config_path: Path) -> WorkerPaths:
    """load_worker_paths가 paths 표만 포함하는 엄격한 TOML 설정을 읽으며 디렉터리를 생성하지 않습니다.

    상대 경로는 설정 파일의 디렉터리를 기준으로 해석합니다. 홈 디렉터리 및 환경 변수
    표기는 확장하지 않고 경로 구성 요소의 문자 그대로 취급합니다.
    """
    config = _read_toml(config_path)
    if set(config) != {"paths"}:
        extras = ", ".join(sorted(set(config) - {"paths"}))
        detail = f"; unknown root keys/tables: {extras}" if extras else ""
        raise ValueError(f"Worker config {config_path} must contain only [paths]{detail}")
    return _parse_paths(config["paths"], config_path)


def _validate_url(url: str, config_path: Path) -> str:
    try:
        if any(character.isspace() or ord(character) < 32 or ord(character) == 127 for character in url):
            raise ValueError("whitespace and control characters are forbidden")
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or not parsed.hostname:
            raise ValueError("must be an absolute http/https URL with a hostname")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("credentials are forbidden")
        if ":" not in parsed.hostname:
            # _validate_url은 URI 등록 이름 문법을 로컬에서 검증합니다. IDNA는 유효한 국제화 이름을
            # 사용할 수 있게 하며, 두 단계 모두 호스트의 주소를 조회하지 않습니다.
            hostname = parsed.hostname.encode("idna").decode("ascii")
            if not re.fullmatch(r"(?:[A-Za-z0-9._~!$&'()*+,;=-]|%[0-9A-Fa-f]{2})+", hostname):
                raise ValueError("hostname contains invalid URI characters")
        if "#" in url:
            raise ValueError("fragments are forbidden")
        # _validate_url은 port 속성에 접근하여 숫자 형식과 범위를 검증합니다. 명시적인 빈 포트도
        # 거부하며, 포트 생략은 허용하고 스킴의 기본 포트를 사용합니다.
        parsed.port
        if parsed.netloc.endswith(":"):
            raise ValueError("port must be valid when supplied")
    except ValueError as error:
        raise ValueError(f"Worker config {config_path}: invalid inference.url: {error}") from error
    return url


def _parse_inference(value: object, paths: WorkerPaths, config_path: Path) -> InferenceSettings:
    values = _require_table(value, "inference", config_path)
    common = ("mode", "provider", "model", "revision")
    # _parse_inference는 모드별 허용 키를 검사하기 전에 managed/external 모드를 확정합니다.
    if "mode" not in values:
        raise ValueError(f"Worker config {config_path}, [inference]: missing keys: mode")
    mode = _require_string(values, "mode", config_path, "inference")
    if mode not in {"managed", "external"}:
        raise ValueError(f"Worker config {config_path}: inference.mode must be managed or external")
    managed_names = ("binary", "models_dir", "log_dir")
    startup_names = ("startup_idle_seconds", "startup_restarts")
    _require_keys(values, common + (managed_names if mode == "managed" else ("url",)), config_path,
                  "[inference]", optional=startup_names if mode == "managed" else ())
    identity = {name: _require_string(values, name, config_path, "inference") for name in common}
    providers = {"ollama", "mlx"} if mode == "managed" else {"ollama", "openai"}
    if identity["provider"] not in providers:
        raise ValueError(f"Worker config {config_path}: invalid inference.provider for {mode} mode; expected {', '.join(sorted(providers))}")
    if mode == "external":
        url = _validate_url(_require_string(values, "url", config_path, "inference"), config_path)
        return InferenceSettings(**identity, url=url, binary=None, models_dir=None, log_dir=None)

    idle = values.get("startup_idle_seconds", InferenceSettings.startup_idle_seconds)
    if type(idle) not in (int, float) or idle <= 0 or (isinstance(idle, float) and not math.isfinite(idle)):
        raise ValueError(f"Worker config {config_path}: inference.startup_idle_seconds must be a positive finite number")
    restarts = values.get("startup_restarts", InferenceSettings.startup_restarts)
    if type(restarts) is not int or restarts < 0:
        raise ValueError(f"Worker config {config_path}: inference.startup_restarts must be a nonnegative integer")
    resolved = {
        name: _resolve_path(_require_string(values, name, config_path, "inference"), config_path, f"inference.{name}", "file" if name == "binary" else "directory")
        for name in managed_names
    }
    for name in ("models_dir", "log_dir"):
        for boundary in ("checkout_dir", "public_dir"):
            protected = getattr(paths, boundary)
            if _overlap(resolved[name], protected):
                raise ValueError(
                    f"Worker config {config_path}: inference.{name} ({resolved[name]}) and paths.{boundary} "
                    f"({protected}) overlap; choose disjoint directory trees"
                )
    binary = resolved["binary"]
    if binary == paths.public_dir or paths.public_dir in binary.parents:
        raise ValueError(f"Worker config {config_path}: inference.binary ({binary}) must not be inside paths.public_dir ({paths.public_dir})")
    if identity['provider'] == 'mlx':
        # Python은 가상 환경의 실행 링크를 통해 시작해야 그 환경의 MLX를 찾습니다.
        link = config_path.parent / values['binary']
        interpreter = link.parent.resolve() / link.name
        if interpreter == paths.public_dir or paths.public_dir in interpreter.parents:
            raise ValueError('inference.binary must not be inside paths.public_dir')
        resolved['binary'] = interpreter
    return InferenceSettings(**identity, url=None, **resolved, startup_idle_seconds=idle, startup_restarts=restarts)


def _parse_resources(value: object, config_path: Path) -> ResourceSettings:
    values = _require_table(value, "resources", config_path)
    _require_keys(values, ("platform", "min_available_bytes", "max_load_per_cpu"), config_path, "[resources]")
    platform = _require_string(values, "platform", config_path, "resources")
    if platform not in {"linux", "macos"}:
        raise ValueError(f"Worker config {config_path}: resources.platform must be linux or macos")
    minimum = values["min_available_bytes"]
    if type(minimum) is not int or minimum <= 0:
        raise ValueError(f"Worker config {config_path}: resources.min_available_bytes must be a positive integer")
    load = values["max_load_per_cpu"]
    if type(load) not in (int, float) or load <= 0 or (isinstance(load, float) and not math.isfinite(load)):
        raise ValueError(f"Worker config {config_path}: resources.max_load_per_cpu must be a positive finite number")
    return ResourceSettings(platform=platform, min_available_bytes=minimum, max_load_per_cpu=load)


def _parse_retention(value: object, config_path: Path) -> RetentionSettings:
    values = _require_table(value, 'retention', config_path)
    unknown = set(values) - {item.name for item in fields(RetentionSettings)}
    if unknown:
        raise ValueError(f"Worker config {config_path}, [retention]: unknown keys/tables: {', '.join(sorted(unknown))}")
    for name, limit in values.items():
        if type(limit) is not int or limit <= 0:
            raise ValueError(f'Worker config {config_path}: retention.{name} must be a positive integer')
    settings = RetentionSettings(**values)
    for name in ('cache_max_bytes', 'log_max_bytes', 'max_bundle_bytes'):
        if getattr(settings, name) > settings.max_storage_bytes:
            raise ValueError(f'Worker config {config_path}: retention.{name} must not exceed retention.max_storage_bytes')
    return settings


def _publication_remote(remote: str, config_path: Path) -> str:
    try:
        if any(character.isspace() or ord(character) < 32 or ord(character) == 127 for character in remote):
            raise ValueError("whitespace and control characters are forbidden")
        if Path(remote).is_absolute():
            return remote
        parsed = urlsplit(remote)
        if parsed.scheme != "https" or "?" in remote or "#" in remote:
            raise ValueError("expected an absolute local path or https URL without query/fragment")
        # _publication_remote는 검토된 URL 문법·자격 증명·포트 검사를 재사용하며 네트워크를 탐색하지 않습니다.
        _validate_url(remote, config_path)
    except ValueError as error:
        raise ValueError(f"Worker config {config_path}: invalid publication.remote: {error}") from error
    return remote


def _parse_publication(value: object, config_path: Path) -> PublicationSettings:
    values = _require_table(value, "publication", config_path)
    if "mode" not in values:
        raise ValueError(f"Worker config {config_path}, [publication]: missing keys: mode")
    mode = _require_string(values, "mode", config_path, "publication")
    if mode == 'drive':
        _require_keys(values, ('mode', 'remote', 'folder_id', 'file_id'), config_path, '[publication]')
        remote = _require_string(values, 'remote', config_path, 'publication')
        if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 _.\-]*:', remote) is None:
            raise ValueError(f'Worker config {config_path}: invalid publication.remote; use a configured rclone remote name ending in :')
        ids = {}
        for name in ('folder_id', 'file_id'):
            identifier = _require_string(values, name, config_path, 'publication')
            if re.fullmatch(r'[A-Za-z0-9_-]{10,200}', identifier) is None:
                raise ValueError(f'Worker config {config_path}: invalid publication.{name}')
            ids[name] = identifier
        return PublicationSettings(mode=mode, repository=None, workflow=None, remote=remote, **ids)
    if mode not in {"directory", "github"}:
        raise ValueError(f"Worker config {config_path}: publication.mode must be directory, drive or github")
    names = ("mode",) if mode == "directory" else ("mode", "repository", "workflow", "remote")
    _require_keys(values, names, config_path, "[publication]")
    if mode == "directory":
        return PublicationSettings(mode=mode, repository=None, workflow=None, remote=None)
    repository = _require_string(values, "repository", config_path, "publication")
    if re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*", repository) is None:
        raise ValueError(f"Worker config {config_path}: invalid publication.repository; expected owner/name")
    workflow = _require_string(values, "workflow", config_path, "publication")
    if re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.ya?ml", workflow) is None:
        raise ValueError(f"Worker config {config_path}: invalid publication.workflow; expected a .yml/.yaml basename")
    remote = _publication_remote(_require_string(values, "remote", config_path, "publication"), config_path)
    return PublicationSettings(mode=mode, repository=repository, workflow=workflow, remote=remote)


def load_worker_config(config_path: Path) -> WorkerConfig:
    """load_worker_config가 전체 작업자 TOML 설정을 검증하며 호스트 탐색, 실행 환경 준비 또는 작업 시작은 수행하지 않습니다.

    작업자 및 추론 경로는 설정 파일의 디렉터리를 기준으로 해석하고 심볼릭 링크를
    따라갑니다. 홈 디렉터리 및 환경 변수 표기는 문자 그대로 취급합니다. 공개 대상의
    remote 문자열은 저장소 식별 정보와 별개로 정확히 유지합니다. 설정 선언만으로
    엔드포인트, 모델 가중치 또는 원격 준비 상태를 확인하거나 작업자를 활성화하지 않습니다.
    """
    config = _read_toml(config_path)
    _require_keys({key: value for key, value in config.items() if key not in {'retention', 'deployment'}},
                  ("paths", "inference", "resources", "publication"), config_path, "root")
    paths = _parse_paths(config["paths"], config_path)
    inference = _parse_inference(config["inference"], paths, config_path)
    resources = _parse_resources(config["resources"], config_path)
    publication = _parse_publication(config["publication"], config_path)
    retention = _parse_retention(config.get('retention', {}), config_path)
    deployment = None
    if 'deployment' in config:
        if publication.mode != 'drive':
            raise ValueError(f'Worker config {config_path}: deployment requires Drive publication')
        values = _require_table(config['deployment'], 'deployment', config_path)
        _require_keys(values, ('repository', 'workflow'), config_path, '[deployment]')
        repository = _require_string(values, 'repository', config_path, 'deployment')
        workflow = _require_string(values, 'workflow', config_path, 'deployment')
        if re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*', repository) is None:
            raise ValueError(f'Worker config {config_path}: invalid deployment.repository; expected owner/name')
        if re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*\.ya?ml', workflow) is None:
            raise ValueError(f'Worker config {config_path}: invalid deployment.workflow; expected a .yml/.yaml basename')
        deployment = DeploymentSettings(repository, workflow)
    return WorkerConfig(paths=paths, inference=inference, resources=resources, publication=publication,
                        retention=retention, deployment=deployment)
