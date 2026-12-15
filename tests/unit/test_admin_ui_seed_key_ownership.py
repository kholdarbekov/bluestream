"""Every admin page owns its translation keys: one writer, and one text per key within a namespace.

`translations` is unique on ``(key, language)`` only and `Translation.bulk_create_or_update` re-assigns `category`
on every upsert. While the page seeds wrote BARE keys (`status`, `created`, `search_placeholder`), two pages that
used the same word shared one row: the last seed run decided its text and category for both, and the other page
lost the key (decision batch 2026-12-02, B21).

The fix lives at the storage layer: `AdminUiTranslationService.seed_namespace` stores a page's key as
``<category>.<key>`` (`ui_tryouts.status`) and strips the prefix when it serves the namespace, so two pages can no
longer write the same row. That only holds while every page seed writes through it, which the first test pins.
Two seeds that feed ONE namespace (ui_staff = staff + van stock; ui_bottle_tracking = the page + its linked-accounts
drawer) still write the same rows, so the second test keeps them in agreement.
"""

import importlib.util
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SEED_GLOB = "seed_ui_*.py"
LANGUAGES = ("en", "uz", "ru")


def _seed_paths():
    paths = sorted((ROOT / "scripts").glob(SEED_GLOB))
    assert paths, f"no {SEED_GLOB} found under scripts/"
    return paths


def _load(path):
    """Import a seed module WITHOUT running it: `main()`/`run()` are `__main__`-guarded."""
    spec = importlib.util.spec_from_file_location(f"_seed_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _catalogs(module):
    """Yield {lang: {bare key: value}} for every translation table in a seed.

    Every shape is read from the module's real objects rather than re-parsed,
    so a seed cannot drift away from this check:
      * a `build_table()` builder -- the seed assembles its {lang: {key: value}}
        table at run time (ui_settings: registry English + the uz/ru modules in
        scripts/ui_settings_translations/); call the very function the seed
        writes, and nothing else, so what is checked is what gets stored
      * language-major -- {"en": {...}, "uz": {...}, "ru": {...}}
      * key-major      -- {key: (en, uz, ru)}  (bottle-tracking linked accounts)
    """
    builder = getattr(module, "build_table", None)
    if callable(builder):
        table = builder()
        yield {lang: table[lang] for lang in LANGUAGES}
        return
    for value in vars(module).values():
        if not isinstance(value, dict) or not value:
            continue
        if set(LANGUAGES) <= set(value) and all(isinstance(v, dict) for v in value.values()):
            yield {lang: value[lang] for lang in LANGUAGES}
        elif all(isinstance(v, tuple) and len(v) == len(LANGUAGES) for v in value.values()):
            yield {lang: {k: v[i] for k, v in value.items()} for i, lang in enumerate(LANGUAGES)}


def _category_of(module):
    """The `ui_*` category a seed declares (its `*CATEGORY` constant)."""
    categories = {
        value
        for name, value in vars(module).items()
        if name.endswith("CATEGORY") and isinstance(value, str) and value.startswith("ui_")
    }
    assert len(categories) == 1, f"{module.__name__} declares categories {sorted(categories)}; expected exactly one"
    return categories.pop()


def test_every_scoped_seed_writes_through_seed_namespace():
    """A page seed that calls the upsert directly writes BARE keys again, and the collisions come back."""
    direct, missing = [], []
    for path in _seed_paths():
        source = path.read_text(encoding="utf-8")
        if "Translation.bulk_create_or_update(" in source:
            direct.append(path.name)
        if "AdminUiTranslationService.seed_namespace(" not in source:
            missing.append(path.name)
    assert not direct, f"these page seeds bypass AdminUiTranslationService.seed_namespace: {direct}"
    assert not missing, f"these page seeds never call AdminUiTranslationService.seed_namespace: {missing}"


def test_seeds_sharing_a_namespace_agree_on_every_key():
    """Two seeds of one namespace write the SAME stored row; different text means the last run wins."""
    by_category = defaultdict(lambda: defaultdict(dict))  # category -> (key, lang) -> {seed: value}
    seeds_of = defaultdict(set)
    for path in _seed_paths():
        module = _load(path)
        category = _category_of(module)
        catalogs = list(_catalogs(module))
        assert catalogs, f"{path.name} yielded no translation table: teach _catalogs its shape"
        seeds_of[category].add(path.name)
        for catalog in catalogs:
            for lang, pairs in catalog.items():
                for key, value in pairs.items():
                    by_category[category][(key, lang)][path.name] = value

    # The two shared namespaces must be seen, or the check below passes vacuously.
    assert seeds_of["ui_staff"] == {"seed_ui_staff_translations.py", "seed_ui_van_stock_translations.py"}
    assert seeds_of["ui_bottle_tracking"] == {
        "seed_ui_bottle_tracking_translations.py",
        "seed_ui_bottle_tracking_linked_accounts.py",
    }

    disagreements = [
        f"  {category} {key!r} [{lang}]: {dict(sorted(by_seed.items()))}"
        for category, rows in sorted(by_category.items())
        for (key, lang), by_seed in sorted(rows.items())
        if len(set(by_seed.values())) > 1
    ]
    assert not disagreements, (
        "Seeds of one namespace write these keys with different text; only the last run survives:\n"
        + "\n".join(disagreements)
    )
