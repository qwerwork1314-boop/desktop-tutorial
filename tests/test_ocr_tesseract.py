"""Real OCR path (Tesseract) on SYNTHETIC frames - proves preprocessing + plumbing."""

from conftest import requires_tesseract
from gtao_agent.capture.base import Frame
from gtao_agent.perception.engine import PerceptionEngine
from gtao_agent.perception.layout import HudLayout
from gtao_agent.perception.menu import fuzzy_index
from gtao_agent.perception.ocr import TesseractOcr
from gtao_agent.sim.synthetic import SyntheticHud, SyntheticMenu, render


@requires_tesseract
def test_objective_text_ocr():
    im, _ = render(SyntheticHud(objective="Go to the Kosatka.", seed=2))
    obs = PerceptionEngine(HudLayout(), TesseractOcr()).analyze(Frame(im, 0.0, 0, "t"))
    assert obs.objective_text is not None and "Kosatka" in obs.objective_text


@requires_tesseract
def test_menu_rows_and_title_ocr():
    items = ["Body Armor", "Snacks", "Parachutes", "Ammo"]
    im, _ = render(SyntheticHud(menu=SyntheticMenu("Inventory", items, selected=1, right_text={1: "12/30"})))
    menu = PerceptionEngine(HudLayout(), TesseractOcr()).read_menu(Frame(im, 0.0, 0, "t"))
    assert menu.open and menu.selected == 1
    assert menu.title == "Inventory" and menu.counter == (2, 4)
    for i, label in enumerate(items):
        assert fuzzy_index(menu.items, label) == i
