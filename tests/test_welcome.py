"""The pre-sign-in page: one self-contained file that oauth2-proxy uses as its sign-in template."""
import re

from dashboard.app import WELCOME, render_welcome


def test_template_uses_only_the_fields_oauth2_proxy_provides():
    fields = set(re.findall(r"\{\{\s*([^}]*?)\s*\}\}", WELCOME.read_text()))
    assert fields == {".ProxyPrefix", ".Redirect"}


def test_sign_in_buttons_go_to_oauth2_start_and_return_to_the_page_asked_for():
    html = render_welcome("/oauth2", "/?panel=stocks")
    assert "{{" not in html
    assert html.count('action="/oauth2/start"') >= 1
    assert html.count('action="/oauth2/start"') == html.count('name="rd" value="/?panel=stocks"')
    assert "Sign in with Google" in html


def test_page_loads_nothing_from_behind_the_login():
    html = WELCOME.read_text()
    assert not re.search(r'(src|href)="/(?!/)', html), "assets under / need a sign-in; inline them instead"
