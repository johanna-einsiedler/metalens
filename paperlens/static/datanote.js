// What an extraction sends to the model provider, and whose data policy then applies: the
// notice above "Run extraction" on MASEMiner. Pure (choices in, HTML out), so node can test it.
// It has to say what extract._default_complete does: page images by default, the text layer for
// DeepSeek or when "send as text" is ticked, never more than pdf_utils.MAX_PAGES pages.
import { esc } from "/static/grammar.js";

export const MAX_PAGES = 40;      // pdf_utils.MAX_PAGES (tests/test_datanote_js.py compares the two)

export const POLICIES = {
  openai: { name: "OpenAI", url: "https://developers.openai.com/api/docs/guides/your-data" },
  google: { name: "Google (Gemini API)", url: "https://ai.google.dev/gemini-api/terms" },
  anthropic: { name: "Anthropic", url: "https://platform.claude.com/docs/en/build-with-claude/api-and-data-retention" },
  deepseek: { name: "DeepSeek", url: "https://cdn.deepseek.com/policies/en-US/deepseek-open-platform-terms-of-service.html" },
  mistral: { name: "Mistral", url: "https://legal.mistral.ai/terms/privacy-policy" },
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
  const self = provider === "local", p = POLICIES[provider];
  const who = self ? "the model server you entered" : p ? p.name : "the model provider";
  const asText = provider === "deepseek" || (self && text);
  const onMachine = self && localMode && isLoopback(baseUrl);

  const upload = localMode ? "MASEMiner reads the PDF on this computer. " : "The PDF is uploaded to our server, which prepares it for the model. ";
  const sent = asText
    ? `<b>Sent to ${esc(who)}:</b> the extracted text of the paper (first ${MAX_PAGES} pages), with the prompt. Page images and figures are not sent.`
    : `<b>Sent to ${esc(who)}:</b> an image of every page (first ${MAX_PAGES} pages), with everything visible on it, including text, tables, figures and any annotations, and the prompt. The PDF file itself is not sent.`;

  let policy;
  if (onMachine) policy = "The server address is on this computer, so the paper is not sent to an outside provider unless that server forwards it.";
  else if (self) policy = "The data policy of whoever runs that server applies. Check how it stores and uses what it receives before you upload.";
  else policy = (account === "service" ? `This run uses our account with ${esc(who)}, and that provider’s data policy applies. ` : `This run uses your own account with ${esc(who)}, and that provider’s data policy applies. `)
    + "Policies differ between providers and account types, including how long content is kept and whether it may be used for training. Check the current policy before you upload"
    + (p ? `: <a href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.name)} data terms</a>.` : ".");

  return `<b class="dn-title">What happens to your paper</b><p>${upload}${sent}</p><p>${policy} <a href="/faq#pdfs" target="_blank">More in the FAQ</a></p>`;
}
