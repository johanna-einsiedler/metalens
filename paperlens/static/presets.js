// /presets — the preset inventory on its own page, for a product whose menu keeps one
// (MASEMiner). On Metalens the same tiles are the "Extraction Presets" section of the
// Workflows page, and this address leads there.
import { renderPresetTiles } from "/static/preset_tiles.js";
renderPresetTiles(document.querySelector("#pr-tiles"));
