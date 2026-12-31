"""MASEMiner's notice on the upload step (static/datanote.js): what each mode sends to the model
provider and whose data policy applies. Run through node (skipped when node is absent)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from paperlens import pdf_utils, providers

_STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "paperlens", "static")


def _read(name: str) -> str:
    with open(os.path.join(_STATIC, name), encoding="utf-8") as f:
        return f.read()


def _js(expr: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    # the browser resolves /static/…; node gets the one helper the module imports inlined
    src = re.sub(r'^import \{ esc \}.*$', "const esc = (s) => String(s);", _read("datanote.js"), flags=re.M)
    r = subprocess.run([node, "--input-type=module", "-e", f"{src}\nprocess.stdout.write(JSON.stringify({expr}));"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _note(**kw) -> str:
    return _js(f"dataNote({json.dumps(kw)})")


def test_the_notice_agrees_with_the_server() -> None:
    assert _js("MAX_PAGES") == pdf_utils.MAX_PAGES
    models = [m["value"] for ms in json.loads(_read("models.json"))["providers"].values() for m in ms]
    assert _js(f"{json.dumps(models)}.map(providerOf)") == [providers.get_provider(m) for m in models]


def test_page_images_are_the_default_and_the_policy_is_linked() -> None:
    for p in ("openai", "google", "anthropic", "mistral"):
        n = _note(provider=p)
        assert "an image of every page" in n and "extracted text" not in n
        assert "your own account" in n and "data policy applies" in n and 'href="https://' in n


def test_text_is_said_only_where_text_is_sent() -> None:
    assert "the extracted text" in _note(provider="deepseek")
    assert "the extracted text" in _note(provider="local", baseUrl="https://gpu.example.org", text=True)
    assert "an image of every page" in _note(provider="local", baseUrl="https://gpu.example.org")
    assert "an image of every page" in _note(provider="openai", text=True)      # the box is the self-hosted server's only


def test_credits_run_on_our_account_and_an_unknown_provider_is_not_named() -> None:
    assert "our account with Google" in _note(account="service", provider="google")
    assert "the model provider" in _note(account="service", provider="")


def test_only_a_local_app_with_a_local_server_keeps_the_paper_on_the_machine() -> None:
    here = "not sent to an outside provider"
    assert here in _note(provider="local", baseUrl="http://localhost:11434", localMode=True)
    assert here not in _note(provider="local", baseUrl="http://localhost:11434")
    assert here not in _note(provider="local", baseUrl="http://192.168.1.5:8000", localMode=True)
    assert "uploaded to our server" in _note(provider="openai")
    assert "uploaded to our server" not in _note(provider="openai", localMode=True)


def test_the_upload_step_carries_it_on_maseminer() -> None:
    html, js = _read("extract.html"), _read("extract.js")
    assert html.index('id="data-note"') < html.index('id="legal-ok"')            # read before the confirmation
    assert "el.hidden = !isMaseminer();" in js
