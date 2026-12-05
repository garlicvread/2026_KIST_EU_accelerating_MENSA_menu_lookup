"""식단 갱신을 담당하는 RefreshService가 원본 수집, 메뉴 검사, 번역, 공개 함수를 순서대로 호출합니다."""

from copy import deepcopy

from mensa.menu_contract import retain_published_days, validate_menu


def _publication_content(menu):
    """원본 확인 시각·HTML 해시만 제외하고 공개 메뉴의 모든 필드를 비교합니다."""
    content = deepcopy(menu)
    del content['source']['fetched_at']
    del content['source']['sha256']
    return content


class RefreshService:
    """RefreshService가 수집한 메뉴를 생성 전에 검사하고, 메뉴와 번역 캐시를 공개 전에 검증합니다. 실제 수집·번역·공개 작업은 호출자가 전달한 함수가 수행합니다."""

    def __init__(self, *, source, coverage_guard, translate, validator, publisher, menu_transform=None,
                 on_source_checked=None):
        for name, port in (
            ('source', source), ('coverage_guard', coverage_guard),
            ('translate', translate), ('validator', validator), ('publisher', publisher),
        ):
            if not callable(port):
                raise TypeError(f'{name} must be callable')
        self._source = source
        self._coverage_guard = coverage_guard
        self._translate = translate
        self._validator = validator
        self._publisher = publisher
        if menu_transform is not None and not callable(menu_transform):
            raise TypeError('menu_transform must be callable')
        self._menu_transform = menu_transform
        if on_source_checked is not None and not callable(on_source_checked):
            raise TypeError('on_source_checked must be callable')
        self._on_source_checked = on_source_checked

    def refresh(self, previous, cache, phrases, *, checkpoint=None):
        """RefreshService.refresh가 원본 메뉴를 수집·검증하고 유효 기간을 확인한 뒤 번역 캐시를 만들고, 메뉴·번역 쌍을 검증·공개하여 반환합니다."""
        if checkpoint is not None and not callable(checkpoint):
            raise TypeError('checkpoint must be callable')
        menu = self._source()
        validate_menu(menu, previous=previous)
        self._coverage_guard(menu)
        if self._on_source_checked is not None:
            self._on_source_checked(deepcopy(menu))
        # 새 원본의 검사에 통과한 뒤 지난 공개 날짜를 보존합니다.
        # 번역이 없는 보존 항목도 원문으로 표시할 수 있습니다.
        menu = retain_published_days(menu, previous)
        if self._menu_transform is not None:
            menu = self._menu_transform(menu)
            validate_menu(menu, previous=previous)
        # 수집기 상태는 별도 기록합니다. 내용이 같은 공개 메뉴는 기존 원본 출처와
        # 바이트를 유지하되 번역 병합·사용 기록·검증·게시 복구는 계속 실행합니다.
        if previous is not None and _publication_content(menu) == _publication_content(previous):
            menu = deepcopy(previous)
        candidate = self._translate(menu, cache, phrases, checkpoint=checkpoint)
        self._validator(menu, candidate)
        self._publisher(menu, candidate, previous=previous)
        return menu, candidate
