"""Regression checks for the self-contained SAJLOR Technologies Webconfig."""
from html.parser import HTMLParser
from xml.etree import ElementTree

from fastapi.testclient import TestClient

from icshub.app import create_app

AUTH = ("admin", "test-password-12345")


class PageAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.images = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            assert attrs["id"] not in self.ids
            self.ids.add(attrs["id"])
        if tag == "img":
            self.images.append(attrs)


def test_local_brand_assets_and_palette(tmp_path):
    app = create_app(tmp_path / "hub.db", *AUTH, schedule=False)
    with TestClient(app) as client:
        response = client.get("/", auth=AUTH)
        assert response.status_code == 200
        assert "<title>ICS Hub | SAJLOR Technologies</title>" in response.text
        parser = PageAssets()
        parser.feed(response.text)
        logo = next(img for img in parser.images if img.get("alt") == "SAJLOR Technologies")
        assert logo["src"] == "/static/sajlor-technologies.svg"
        svg = client.get(logo["src"])
        assert svg.status_code == 200
        assert svg.headers["content-type"].startswith("image/svg+xml")
        root = ElementTree.fromstring(svg.content)
        assert root.attrib["width"] == "1932"
        assert root.attrib["height"] == "644"
        assert root.find("{http://www.w3.org/2000/svg}title").text == "SAJLOR Technologies — color-dark"
        css = client.get("/static/style.css").text
        for token in (
            "--workspace: #000000",
            "--rail: #0B0B0E",
            "--panel: #121216",
            "--accent: #255BFF",
            "--on-accent: #FFFFFF",
            "--accessible-border: #777782",
            "--success: #55D98C",
            "--warning: #FFB84D",
            "--error: #FF6579",
        ):
            assert token in css
        assert "https://" not in css and "@import" not in css
        assert {"sync-all", "add-source", "add-output", "refresh",
                "source-dialog", "output-dialog", "preview-dialog", "nav-config",
                "config-view", "sftp-form", "sftp-test", "sftp-publish",
                "sftp-pending", "sftp-save", "source-all-day", "preview-warning"} <= parser.ids
