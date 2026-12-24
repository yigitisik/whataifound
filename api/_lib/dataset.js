// The registry as /api/dataset serves it.
//
// ENTRIES is a *projection*, not the raw registry. /api/dataset promises a named set of
// fields; data/entries.json stays free to gain fields without breaking a consumer. The
// contract is documented under "The dataset endpoint" in docs/SCHEMA.md. The field list
// is DATASET_FIELDS in scripts/build-site.py, which writes it between the markers here
// and into openapi.json, so the two cannot disagree.
//
// The entries are read from data/entries.json when the function starts (see entries.js),
// so adding an entry does not change this file.
import { SOURCE } from "./entries.js";

/*DATASET:START*/
export const FIELDS_SERVED = ["id", "title", "claim", "field", "date", "added", "lab", "model", "verification", "autonomy", "tags", "humans", "year_posed", "sources", "registrations", "url"];
/*DATASET:END*/

const SITE = "https://whataifound.org";
const isEmpty = (v) => v === undefined || v === null || v === "" || (Array.isArray(v) && !v.length);

/** The promised fields in their promised order. An optional field the entry does not
 *  carry is omitted rather than sent as null. `url` is the one derived field: a consumer
 *  should not have to know how a finding's address is built. */
function project(e) {
  const rec = {};
  for (const k of FIELDS_SERVED) {
    const v = k === "url" ? `${SITE}/finding/${e.id}` : e[k];
    if (!isEmpty(v)) rec[k] = v;
  }
  return Object.freeze(rec);
}

export const ENTRIES = Object.freeze(SOURCE.map(project));

/** The latest date the data itself carries, revisions included. Not a clock. */
export const GENERATED = SOURCE
  .flatMap((e) => [e.added, ...(e.revisions || []).map((r) => r.date)])
  .filter(Boolean)
  .sort()
  .at(-1) || "";
