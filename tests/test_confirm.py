import httpx
import pytest

from mkfin.confirm import Example, examples, page_text, shows_rate, unconfirmed


@pytest.mark.parametrize(
    ("text", "rate", "expected"),
    [
        ("фиксна 3,60 % годишно", 3.6, True),
        ("13 месеци 3.60% 2,60%", 3.6, True),
        ("Денари 0.46 0.90", 0.46, True),
        ("од 5% до 5,4%", 5.0, True),
        ("5,00% годишна", 5.0, True),
        ("Регуларен 1.00", 1.0, True),
        ("рок до 5 години", 5.0, False),
        ("најмалку 1.000 ЕУР", 1.0, False),
        ("13,60%", 3.6, False),
        ("3,65%", 3.6, False),
        ("6 месечен ЕУРИБОР + 3.6%", 3.6, False),
        ("маргина од 3,6 процентни поени, 3,6 п.п.", 3.7, False),
        ("маргина 3,6 п.п.", 3.6, False),
    ],
)
def test_a_rate_on_a_page(text, rate, expected):
    assert shows_rate(text, rate) is expected


def test_text_that_a_script_puts_on_the_page():
    page = r"""<html><body><p>Кредит</p><script>
        x = {"Content": "<ul>\n<li>3,65% фиксна<\/li><\/ul>"}</script></body></html>"""
    assert "3,65% фиксна" in page_text(page.encode())


def test_who_confirms_what(make_fetcher, make_offer):
    seen = []

    def pages(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/robots.txt":
            seen.append(str(request.url))
        return httpx.Response(200 if "nlb" in request.url.host else 404, text="<p>4,10%</p>")

    offers = [
        make_offer(id="yes", source_url="https://www.nlb.mk/kredit#cta"),
        make_offer(id="other", source_url="https://www.nlb.mk/kredit", rate=4.2),
        make_offer(id="gone", source_url="https://www.kb.mk/"),
        make_offer(id="closed", institution_id="fulm", source_url="https://www.fulm.com.mk/"),
        make_offer(id="no-link", source_url="https://sporedi.nbrm.mk/loans"),
    ]
    reasons = unconfirmed(offers, make_fetcher(pages))
    assert set(reasons) == {"other", "gone", "closed", "no-link"}
    assert "does not show 4.2%" in reasons["other"] and "404" in reasons["gone"]
    # One request per page, and none to a site whose terms forbid it.
    assert sorted(seen) == ["https://www.kb.mk/", "https://www.nlb.mk/kredit"]


def pdf(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET"
    objects = [
        "<</Type/Catalog/Pages 2 0 R>>",
        "<</Type/Pages/Kids[3 0 R]/Count 1>>",
        "<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 200]/Contents 4 0 R"
        "/Resources<</Font<</F1<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>>>>>>>",
        f"<</Length {len(stream)}>>stream\n{stream}\nendstream",
    ]
    body = "%PDF-1.4\n"
    offsets = []
    for number, content in enumerate(objects, 1):
        offsets.append(len(body))
        body += f"{number} 0 obj\n{content}\nendobj\n"
    table = "".join(f"{o:010} 00000 n \n" for o in offsets)
    start = len(body)
    body += f"xref\n0 5\n0000000000 65535 f \n{table}"
    return f"{body}trailer<</Size 5/Root 1 0 R>>\nstartxref\n{start}\n%%EOF".encode()


def test_a_bank_with_a_pdf_rate_list(make_fetcher, make_offer):
    link = '<a href="/media/lista_0112.pdf"> Листа на каматни стапки </a>'

    def site(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(".pdf"):
            return httpx.Response(200, content=pdf("MKD 0.46 0.90 1.00"))
        return httpx.Response(200, text=f"<html><body>{link}</body></html>")

    common = {"institution_id": "stopanska", "kind": "deposit", "segment": "term"}
    offers = [make_offer(id="a", rate=0.46, **common), make_offer(id="b", rate=0.5, **common)]
    assert list(unconfirmed(offers, make_fetcher(site))) == ["b"]
    link = "<a href='/x'>друго</a>"
    assert set(unconfirmed(offers, make_fetcher(site))) == {"a", "b"}


def test_examples_with_a_rate_and_a_term():
    nlb = (
        "Репрезентативни примери 7,41% СВТ за износ на кредит од 1.500.000 МКД, каматна стапка "
        "6,80%, рок на отплата 120 месеци , трошок 2.000 МКД 5,20% СВТ за износ на кредит од "
        "1.500.000 МКД, каматна стапка 4,7%, рок на отплата 95 месеци"
    )
    assert examples(nlb) == [Example(7.41, 120, 6.8), Example(5.2, 95, 4.7)]
    ttk = (
        "Рок на отплата 360 месеци. Износ на ануитет 333,01 евра. Каматна стапка 2,90% годишна "
        "фиксна к.с. во првите пет години; 4,896% годишна променлива к.с. за остатокот. Годишна "
        "стапка на вкупни трошоци (СВТ) 4,26%. Вкупен износ"
    )
    assert examples(ttk) == [Example(4.26, 360, 2.9, 4.896)]


@pytest.mark.parametrize(
    "text",
    [
        "3,65% фиксна за првите 5 години СВТ 3.88%",  # no term
        "рок на отплата од 95 месеци со фиксна каматна стапка, СВТ изнесува 6,16%",  # no rate
        "2,04% СВТ за износ на кредит од 35.000 ЕУР, каматна маргина 2%, рок на отплата 240 месеци",
    ],
)
def test_an_incomplete_example_is_not_compared(text):
    assert examples(text) == []


def test_an_example_fits_only_the_same_rate_and_term(make_offer):
    offer = make_offer(rate=2.9, term_max_months=360, rate_later=4.896)
    assert Example(4.26, 360, 2.9, 4.896).fits(offer)
    assert Example(4.26, 360, 2.9).fits(offer)
    assert not Example(4.26, 300, 2.9).fits(offer)
    assert not Example(4.26, 360, 3.1).fits(offer)
    assert not Example(4.26, 360, 2.9, 5.2).fits(offer)
