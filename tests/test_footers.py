from html.parser import HTMLParser
import pytest
from app import app

class FooterParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.main_depth = 0
        self.footer_count = 0
        self.footer_inside_main = False
        self.footer_classes = []
    def handle_starttag(self, tag, attrs):
        if tag == "main":
            self.main_depth += 1
        if tag == "footer" and "puna-site-footer" in dict(attrs).get("class", "").split():
            self.footer_count += 1
            self.footer_inside_main |= bool(self.main_depth)
            self.footer_classes.append(dict(attrs)["class"])
    def handle_endtag(self, tag):
        if tag == "main":
            self.main_depth -= 1

@pytest.mark.parametrize("route,variant", [
    ("/", "public"), ("/adhesion", "public"), ("/suivi", "public"),
    ("/cotisation", "public"), ("/tarifs", "public"),
    ("/connexion", "auth"), ("/espace-membre/connexion", "auth"),
])
def test_footer_is_single_and_outside_main(route, variant):
    response = app.test_client().get(route)
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    parser = FooterParser()
    parser.feed(html)
    assert parser.footer_count == 1
    assert not parser.footer_inside_main
    assert parser.footer_classes == ["puna-site-footer puna-site-footer--" + variant]
    assert html.count("Developed by Ir Virgile NVEDA") == 1
    assert 'mailto:nvedamangbauvirgile@gmail.com' in html
    footer = html.split('<footer class="puna-site-footer', 1)[1].split("</footer>", 1)[0]
    assert "/connexion" not in footer and "/gestion" not in footer
    if variant == "auth":
        assert "puna-footer-links" not in footer
        assert "puna-footer-social" not in footer
    else:
        assert 'href="/#contact"' in footer
        assert "sharer.php" not in footer
