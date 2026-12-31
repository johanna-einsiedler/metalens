// What an extraction sends to the model provider, and whose data policy then applies: the
// notice above "Run extraction" on MASEMiner. Pure (choices in, HTML out), so node can test it.
// It has to say what extract._default_complete does: page images by default, the text layer for
// DeepSeek or when "send as text" is ticked, never more than pdf_utils.MAX_PAGES pages.
import { esc } from "/static/grammar.js";

export const MAX_PAGES = 40;      // pdf_utils.MAX_PAGES (tests/test_datanote_js.py compares the two)

// the terms behind "current policy", for the provider chosen
export const POLICIES = {
  openai: { url: "https://developers.openai.com/api/docs/guides/your-data" },
  google: { url: "https://ai.google.dev/gemini-api/terms" },
  anthropic: { url: "https://platform.claude.com/docs/en/build-with-claude/api-and-data-retention" },
  deepseek: { url: "https://cdn.deepseek.com/policies/en-US/deepseek-open-platform-terms-of-service.html" },
  mistral: { url: "https://legal.mistral.ai/terms/privacy-policy" },
};

// The provider a model name belongs to, as providers.get_provider infers it.
export function providerOf(model) {
  const m = String(model || "");
  if (m.startsWith("gemini")) return "google";
  if (m.startsWith("deepseek")) return "deepseek";
  if (m.startsWith("claude")) return "anthropic";
  if (m.startsWith("mistral") || m.startsWith("pixtral")) return "mistral";
  return "openai";
}

export function isLoopback(url) {
  try { return /^(localhost|127(\.\d+){3}|\[::1\])$/.test(new URL(url).hostname); } catch { return false; }
}

// account: "own" (the user's key or server) | "service" (credits or the free paper: our key)
// provider: a POLICIES id, or "local" (a server the user names in baseUrl)
// text: "send as text" is ticked · localMode: the app itself runs on the user's machine
export function dataNote({ account = "own", provider = "", baseUrl = "", text = false, localMode = false } = {}) {
  const self = provider === "local", p = POLICIES[provider], service = account === "service";
  const asText = provider === "deepseek" || (self && text);
  const onMachine = self && localMode && isLoopback(baseUrl);

  const made = localMode
    ? (asText ? "The text of the PDF is extracted on this computer" : "The PDF is converted into images on this computer")
    : (asText ? "The PDF is uploaded to our server, its text is extracted" : "The PDF is uploaded to our server, converted into images");
  const to = self ? "the model server you entered"
    : service ? "the model provider via API through our account" : "your chosen model provider via API through your own account";

  let policy;
  if (onMachine) policy = "That server is on this computer, so the paper is not sent to an outside provider unless the server forwards it.";
  else {
    const current = p ? `<a href="${esc(p.url)}" target="_blank" rel="noopener">current policy</a>` : "current policy";
    policy = (self ? "The data policy of whoever runs that server applies. " : "The provider’s data policy applies. ")
      + "Policies differ between providers and account types, including how long content is kept and whether it may be used for training. "
      + `Check the ${current} before upload.`;
  }
  return `<b class="dn-title">Data processing</b><p>${made} and then sent to ${to}. ${policy}</p>`;
}
