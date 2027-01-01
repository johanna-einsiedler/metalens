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


POLICY = ("The provider’s data policy applies. Policies differ between providers and account types, including how long "
          "content is kept and whether it may be used for training. Check the current policy before upload.")


def _text(**kw) -> str:
    return re.sub(r"<[^>]+>", "", _note(**kw).replace("</b>", ": "))


def test_the_notice_reads_the_same_for_every_provider_that_gets_images() -> None:
    for p in ("openai", "google", "anthropic", "mistral"):
        assert _text(provider=p) == ("Data processing: The PDF is uploaded to our server, converted into images and then sent to "
                                     "your chosen model provider via API through your own account. " + POLICY)
        assert re.search(r'<a href="https://[^"]+"[^>]*>current policy</a>', _note(provider=p))


def test_text_is_said_only_where_text_is_sent() -> None:
    assert "its text is extracted and then sent" in _text(provider="deepseek")
    assert "its text is extracted" in _text(provider="local", baseUrl="https://gpu.example.org", text=True)
    assert "converted into images" in _text(provider="local", baseUrl="https://gpu.example.org")
    assert "converted into images" in _text(provider="openai", text=True)      # the box is the self-hosted server's only


def test_credits_run_on_our_account() -> None:
    for p in ("google", ""):                                                    # "" = the provider is not known
        n = _text(account="service", provider=p)
        assert "the model provider via API through our account" in n and "your own account" not in n and POLICY in n


def test_only_a_local_app_with_a_local_server_keeps_the_paper_on_the_machine() -> None:
    here = "not sent to an outside provider"
    assert here in _text(provider="local", baseUrl="http://localhost:11434", localMode=True)
    assert here not in _text(provider="local", baseUrl="http://localhost:11434")
    assert here not in _text(provider="local", baseUrl="http://192.168.1.5:8000", localMode=True)
    assert "uploaded to our server" not in _text(provider="openai", localMode=True)


def test_the_upload_step_carries_it_on_maseminer_and_for_its_presets() -> None:
    html, js = _read("extract.html"), _read("extract.js")
    assert html.index('id="data-note"') < html.index('id="legal-ok"')            # read before the confirmation
    assert 'el.hidden = !(isMaseminer() || (task === "workflow" && isMasemPreset(presetId)));' in js
    assert "if (n === 4) renderDataNote();" in js                                 # the preset may have changed since


def test_the_maseminer_page_carries_the_general_form() -> None:
    page = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", _read("maseminer.html")))
    assert "Data processing" in page and "The provider’s data policy applies." in page
    assert "through your own account, or through ours" in page and "the extracted text instead of images" in page
