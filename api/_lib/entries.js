// data/entries.json, read once per function instance.
//
// The one place the API opens the registry. registry.js and dataset.js derive what they
// need from it, so adding an entry changes no file under api/.
//
// The file has to be in the deployment bundle. That is stated in vercel.json, under
// functions.includeFiles, rather than left to Vercel's file tracing. If it were ever
// missing, this throws on import and the endpoint answers 500: loud, and never an empty
// registry served with a 200.
import fs from "node:fs";

const RAW = JSON.parse(
  fs.readFileSync(new URL("../../data/entries.json", import.meta.url), "utf8"),
);

/** Every entry, sorted by id, so nothing depends on the order of the source file. */
export const SOURCE = RAW.sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
