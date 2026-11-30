import json
from importlib import resources

import pytest

from gtao_agent.i18n import SUPPORTED_LOCALES, Translator, load_catalog, placeholders


def test_only_two_locales_shipped():
    files = sorted(p.name for p in resources.files("gtao_agent.i18n").iterdir() if p.name.endswith(".json"))
    assert files == ["en-US.json", "zh-TW.json"]
    assert SUPPORTED_LOCALES == ("en-US", "zh-TW")


def test_catalogs_have_same_keys_and_placeholders():
    en, zh = load_catalog("en-US"), load_catalog("zh-TW")
    assert en.keys() == zh.keys()
    for k in en:
        assert placeholders(en[k]) == placeholders(zh[k]), k


def test_catalogs_are_valid_json_and_utf8():
    for loc in SUPPORTED_LOCALES:
        raw = resources.files("gtao_agent.i18n").joinpath(f"{loc}.json").read_text(encoding="utf-8")
        assert json.loads(raw)


def test_translate_and_switch():
    tr = Translator("en-US")
    assert tr.t("status.session", value="X") == "Session: X"
    tr.set_locale("zh-TW")
    assert tr.t("status.session", value="X") == "戰局：X"
    assert tr.t("no.such.key") == "no.such.key"


def test_unsupported_locale_rejected():
    with pytest.raises(ValueError):
        Translator("zh-CN")
