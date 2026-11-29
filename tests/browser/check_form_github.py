"""Headless-Brave check of the form's GitHub saving, against a fake api.github.com injected before the form script.

Usage: .venv/bin/python tests/browser/check_form_github.py [--plant]   (--plant flips one expectation)
Needs Brave and Node (its built-in WebSocket drives Brave over the DevTools protocol; Brave's --dump-dom never returns).
Builds the r020 S01 kit (package 1) in a temp folder. Prints PASS/FAIL per check, never item values; exit 1 on a failure.
"""
import argparse, base64, contextlib, io, json, re, shutil, socket, subprocess, sys, tempfile, time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import gold_set as gs  # noqa: E402

KIT = Path(tempfile.mkdtemp(prefix="formcheck-kit-"))
KIT_ALL = Path(tempfile.mkdtemp(prefix="formcheck-kit-all-"))
with contextlib.redirect_stdout(io.StringIO()):
    gs.run_kit(argparse.Namespace(dump="r020", gold_dir=None, out_dir=str(KIT), packages="1", annotator="S01"))
    gs.run_kit(argparse.Namespace(dump="r020", gold_dir=None, out_dir=str(KIT_ALL), packages="1,2,3,4,5", annotator="S01"))

PLANT = "--plant" in sys.argv
GH = {"repo": "someone/eu-pd-gold-S09", "branch": "main", "dir": "data/gold/r020", "annotator": "S01",
      "guide": "guide.html", "rules": "RULES.html"}
KEY = "github_pat_TEST_0123abc"

MOCK = r"""<script>
(() => {
  const cfg = window.__MOCK = __CFG__;
  if (cfg.seedLs) for (const [k, v] of Object.entries(cfg.seedLs)) localStorage.setItem(k, JSON.stringify(v));
  const log = [];
  let putN = 0;
  const getN = {};
  window.fetch = async (url, opts = {}) => {
    const method = (opts.method || "GET").toUpperCase();
    const entry = { url: String(url), method, auth: (opts.headers || {}).Authorization || null, keepalive: !!opts.keepalive };
    if (opts.body) entry.body = JSON.parse(opts.body);
    log.push(entry);
    const file = String(url).split("?")[0].split("/").pop();
    if (method === "GET") {
      const st = cfg.getStatus || 200;
      if (st !== 200) return new Response('{"message":"no"}', { status: st, headers: cfg.getHeaders || {} });
      const seq = (cfg.getSeq || {})[file];
      let content;
      if (seq) {
        const i = getN[file] || 0;
        content = seq[Math.min(i, seq.length - 1)];
        getN[file] = i + 1;
      } else content = cfg.sheets[file];
      return new Response(JSON.stringify({ sha: "sha0-" + file, content }), { status: 200 });
    }
    const st = (cfg.putStatuses || [])[putN++] || 200;
    entry.status = st;
    if (cfg.putDelay) await new Promise(r => setTimeout(r, cfg.putDelay));
    if (st !== 200) return new Response('{"message":"no"}', { status: st, headers: cfg.putHeaders || {} });
    return new Response(JSON.stringify({ content: { sha: "sha" + putN + "-" + file } }), { status: 200 });
  };
  if (cfg.click) setTimeout(() => { const b = document.getElementById(cfg.click); if (b) b.click(); else window.__noclick = true; }, 1500);
  if (cfg.click2) setTimeout(() => { const b = document.getElementById(cfg.click2.id); if (b) b.click(); else window.__noclick = true; }, cfg.click2.at);
  // Another tab's save (marker, then row; rowAt splits them), written from this tab so no storage event updates its view.
  if (cfg.otherTab) {
    const o = cfg.otherTab, k = "goldset." + o.name + "." + o.coll;
    setTimeout(() => localStorage.setItem("goldset.dirty." + o.name + "." + o.coll + "/" + o.id, JSON.stringify(Date.now())), o.at);
    setTimeout(() => { const m = JSON.parse(localStorage.getItem(k) || "{}"); m[o.id] = o.body; localStorage.setItem(k, JSON.stringify(m)); }, o.rowAt ?? o.at);
  }
  // The page goes hidden (tab closed or switched) before the edit's 450 ms flush.
  if (cfg.hideAt) setTimeout(() => {
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
    document.dispatchEvent(new Event("visibilitychange"));
  }, cfg.hideAt);
  // The tab is refocused (triggers reload + sync check).
  if (cfg.refocusAt) setTimeout(() => {
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "visible" });
    document.dispatchEvent(new Event("visibilitychange"));
  }, cfg.refocusAt);
  setTimeout(() => {
    const pre = document.createElement("pre"); pre.id = "mocklog";
    pre.textContent = JSON.stringify({
      log, conn: document.getElementById("conn").textContent,
      banner: document.getElementById("banner").hidden ? "" : document.getElementById("bannerText").textContent,
      href: location.href, ls: Object.keys(localStorage), noclick: !!window.__noclick,
      answers: JSON.parse(localStorage.getItem("goldset.r020.S01.answers") || "{}"),
      dirty: Object.keys(localStorage).filter(k => k.startsWith("goldset.dirty.")).map(k => k.split(".").pop()).sort(),
      notes: document.getElementById("t-notes")?.value ?? null,
      pressed: [...document.querySelectorAll('[aria-pressed="true"]')].map(b => b.id),
      links: [...document.querySelectorAll(".top-links a")].map(a => a.getAttribute("href")),
    }).replace(/</g, "\\u003c");
    document.body.append(pre);
  }, cfg.reportAt || 9000);
})();
</script>
"""


def kit_data(kit_dir: Path = KIT) -> dict:
    html = (kit_dir / "gold_form.html").read_text(encoding="utf-8")
    start = html.index('<script id="gold-data" type="application/json">')
    block = html[start:html.index("</script>", start)]
    return json.loads(block[block.index(">") + 1:])


def b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode()


def page(cfg: dict, *, drop_remote: bool = False, kit_dir: Path = KIT) -> str:
    template = gs.FORM_TEMPLATE.read_text(encoding="utf-8")
    if drop_remote:
        call = "tsvFor(src, coll, rows[coll], remote[file])"
        assert template.count(call) == 1
        template = template.replace(call, "tsvFor(src, coll, rows[coll])")
    marker = '<script id="gold-data"'
    assert template.count(marker) == 1
    template = template.replace(marker, MOCK.replace("__CFG__", json.dumps(cfg)) + marker)
    return gs.LOCAL_PAGE.format(page=gs.render_form({**kit_data(kit_dir), "github": GH}, template))


def write_page(name: str, cfg: dict, root: Path, *, drop_remote: bool = False, kit_dir: Path = KIT) -> None:
    (root / f"{name}.html").write_text(page(cfg, drop_remote=drop_remote, kit_dir=kit_dir), encoding="utf-8")


def run_all(urls: dict[str, str], work: Path) -> dict:
    """One headless Brave, driven over the DevTools protocol (its --dump-dom never returns here)."""
    profile = work / "profile"
    brave = subprocess.Popen(["brave", "--headless", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}",
                              "--remote-debugging-port=0", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        port_file = profile / "DevToolsActivePort"
        for _ in range(100):
            if port_file.exists() and len(port_file.read_text().split()) == 2:
                break
            time.sleep(0.2)
        port, path = port_file.read_text().split()
        out = subprocess.run(["node", str(Path(__file__).parent / "cdp_run.mjs"), f"ws://127.0.0.1:{port}{path}",
                              *(f"{n}={u}" for n, u in urls.items())], capture_output=True, text=True, timeout=180)
        if out.returncode:
            raise SystemExit("cdp_run failed: " + out.stderr[-600:])
        return json.loads(out.stdout)
    finally:
        brave.terminate()
        brave.wait(timeout=20)


FAILS = 0


def check(name: str, ok: bool, what: str) -> None:
    global FAILS
    FAILS += not ok
    print(("PASS " if ok else "FAIL ") + name + ": " + what)


def main() -> None:
    sheets = {f: (KIT / "data/gold/r020" / f).read_text(encoding="utf-8") for f in ("composers_sheet.tsv", "works_sheet.tsv")}
    blank = {f: b64(t) for f, t in sheets.items()}
    # Load-back: the repository already holds an answer for the first composer.
    head, first, second, *rest = sheets["composers_sheet.tsv"].split("\n")
    cols = head.split("\t"); row = first.split("\t")
    row[cols.index("wikidata_same_person")] = "no"; row[cols.index("notes")] = "given elsewhere"
    answered = {**blank, "composers_sheet.tsv": b64("\n".join([head, "\t".join(row), second, *rest]))}
    # Same shape, but the answer is on the second composer row (conflict_merge / drafts remote).
    row2 = second.split("\t")
    row2[cols.index("wikidata_same_person")] = "no"; row2[cols.index("notes")] = "given elsewhere"
    answered2 = {**blank, "composers_sheet.tsv": b64("\n".join([head, first, "\t".join(row2), *rest]))}
    item1 = first.split("\t")[cols.index("item")]
    item2 = second.split("\t")[cols.index("item")]
    # Quotes: the repository sheet as pandas writes it, a note holding quotes for the first composer.
    import pandas as pd
    frame = pd.read_csv(KIT / "data/gold/r020/composers_sheet.tsv", sep="\t", dtype=str, keep_default_na=False)
    frame.loc[0, ["wikidata_same_person", "notes"]] = ["no", 'says "maybe" here']
    buf = io.StringIO(); frame.to_csv(buf, sep="\t", index=False)
    assert '"says ""maybe"" here"' in buf.getvalue()
    quoted = {**blank, "composers_sheet.tsv": b64(buf.getvalue())}
    # Multi-package remote (packages 1-5) while this tab only holds package 1: extra rows carry answers and quotes.
    c_all = pd.read_csv(KIT_ALL / "data/gold/r020/composers_sheet.tsv", sep="\t", dtype=str, keep_default_na=False)
    w_all = pd.read_csv(KIT_ALL / "data/gold/r020/works_sheet.tsv", sep="\t", dtype=str, keep_default_na=False)
    pkg1_n = len(frame)
    assert len(c_all) > pkg1_n and len(w_all) > 30
    item_extra = c_all.loc[pkg1_n, "item"]
    c_all.loc[pkg1_n, ["wikidata_same_person", "notes"]] = ["no", 'says "keep me" here']
    c_all.loc[len(c_all) - 1, ["styles", "primary_period", "style_source"]] = ["romantic", "romantic", "Grove"]
    w_all.loc[30, ["force_family", "notes"]] = ["choral", 'keep "work" note']
    cbuf, wbuf = io.StringIO(), io.StringIO()
    c_all.to_csv(cbuf, sep="\t", index=False)
    w_all.to_csv(wbuf, sep="\t", index=False)
    multi_sheets = {"composers_sheet.tsv": cbuf.getvalue(), "works_sheet.tsv": wbuf.getvalue()}
    multi = {f: b64(t) for f, t in multi_sheets.items()}
    # Same 5-package remote, plus an answer on row 2 (for oldtab_drafts).
    c_all2 = c_all.copy()
    c_all2.loc[1, ["wikidata_same_person", "notes"]] = ["no", "given elsewhere"]
    c2buf = io.StringIO(); c_all2.to_csv(c2buf, sep="\t", index=False)
    multi_answered2 = {**multi, "composers_sheet.tsv": b64(c2buf.getvalue())}
    # 5-package remote with CRLF, trailing blank line, out-of-band gnd_id fix and trailing space in row 1 notes.
    c_quirk = c_all.copy()
    c_quirk.loc[0, ["gnd_id", "notes"]] = ["11850553X", "trailing "]
    cqbuf = io.StringIO(); c_quirk.to_csv(cqbuf, sep="\t", index=False)
    multi_quirks = {
        "composers_sheet.tsv": b64((cqbuf.getvalue() + "\n").replace("\n", "\r\n")),
        "works_sheet.tsv": b64((wbuf.getvalue() + "\n").replace("\n", "\r\n")),
    }
    # Schema mismatch: remote composers sheet carries an extra column this tab does not know.
    extra_col_lines = [line + ("\textra_col" if i == 0 else "\tx") if line else ""
                       for i, line in enumerate(sheets["composers_sheet.tsv"].split("\n"))]
    extra_col = {**blank, "composers_sheet.tsv": b64("\n".join(extra_col_lines))}
    scenarios = {
        "quotes": ({"sheets": quoted}, "#key=" + KEY),
        "save": ({"sheets": blank, "click": "o-wikidata_same_person-yes"}, "#key=" + KEY),
        "nokey": ({"sheets": blank, "click": "o-wikidata_same_person-yes"}, ""),
        "badkey": ({"sheets": blank, "getStatus": 401, "click": "o-wikidata_same_person-yes"}, "#key=" + KEY),
        "conflict": ({"sheets": blank, "putStatuses": [409], "click": "o-wikidata_same_person-yes"}, "#key=" + KEY),
        "conflict_merge": ({"sheets": blank, "putStatuses": [409],
                            "getSeq": {"composers_sheet.tsv": [blank["composers_sheet.tsv"], answered2["composers_sheet.tsv"]]},
                            "click": "o-wikidata_same_person-yes"}, "#key=" + KEY),
        "loadback": ({"sheets": answered}, "#key=" + KEY),
        "ratelimit": ({"sheets": blank, "putStatuses": [403], "putHeaders": {"x-ratelimit-remaining": "0"},
                       "click": "o-wikidata_same_person-yes"}, "#key=" + KEY),
        "ratelimit2": ({"sheets": blank, "putStatuses": [403], "putHeaders": {"x-ratelimit-remaining": "0"},
                        "click": "o-wikidata_same_person-yes",
                        "click2": {"id": "o-wikidata_same_person-no", "at": 7000}, "reportAt": 14000}, "#key=" + KEY),
        # A slow PUT that succeeds, a second click during it, then a failing PUT: that row must stay marked.
        "editduringput": ({"sheets": blank, "putStatuses": [200, 500], "putDelay": 3000, "click": "o-wikidata_same_person-yes",
                           "click2": {"id": "o-wikidata_same_person-no", "at": 7000}, "reportAt": 16000}, "#key=" + KEY),
        # A slow PUT: the second click lands while the rate-limited PUT is still in flight.
        "ratelimit3": ({"sheets": blank, "putStatuses": [403], "putHeaders": {"x-ratelimit-remaining": "0"}, "putDelay": 3000,
                        "click": "o-wikidata_same_person-yes",
                        "click2": {"id": "o-wikidata_same_person-no", "at": 7000}, "reportAt": 14000}, "#key=" + KEY),
        # Another tab saved row 2 after this tab's last store event; this tab's push must still carry it.
        "othertab": ({"sheets": blank, "click": "o-wikidata_same_person-yes",
                      "otherTab": {"at": 3000, "name": "r020.S01", "coll": "answers", "id": item2,
                                   "body": {"item": item2, "wikidata_same_person": "no"}}}, "#key=" + KEY),
        # Its marker lands before this tab's push reads storage, its row only during the (slow) PUT.
        "othertab_late": ({"sheets": blank, "click": "o-wikidata_same_person-yes", "putDelay": 3000, "reportAt": 12000,
                           "otherTab": {"at": 3000, "rowAt": 7000, "name": "r020.S01", "coll": "answers", "id": item2,
                                        "body": {"item": item2, "wikidata_same_person": "no"}}}, "#key=" + KEY),
        "hideunflushed": ({"sheets": blank, "click": "o-wikidata_same_person-yes", "hideAt": 1600}, "#key=" + KEY),
        # Old 1-package tab vs 5-package remote: zero-click boot must make 0 PUTs; an edit preserves extra rows verbatim.
        "oldtab_boot": ({"sheets": multi}, "#key=" + KEY),
        "oldtab_boot_quirks": ({"sheets": multi_quirks}, "#key=" + KEY),
        "oldtab_edit": ({"sheets": multi, "click": "o-wikidata_same_person-yes"}, "#key=" + KEY),
        "oldtab_refocus": ({"sheets": blank, "refocusAt": 2500,
                            "getSeq": {f: [blank[f], multi[f]] for f in ("composers_sheet.tsv", "works_sheet.tsv")}},
                           "#key=" + KEY),
        "oldtab_conflict_expand": ({"sheets": blank, "putStatuses": [409],
                                    "getSeq": {f: [blank[f], multi[f]] for f in ("composers_sheet.tsv", "works_sheet.tsv")},
                                    "click": "o-wikidata_same_person-yes"}, "#key=" + KEY),
        "oldtab_other_dirty": ({"sheets": multi, "click": "o-wikidata_same_person-yes",
                                "otherTab": {"at": 500, "name": "r020.S01", "coll": "answers", "id": item_extra,
                                             "body": {"item": item_extra, "wikidata_same_person": "yes"}}}, "#key=" + KEY),
        "oldtab_guard_cols": ({"sheets": extra_col, "click": "o-wikidata_same_person-yes",
                               "seedLs": {"goldset.r020.S01.answers": {item2: {"item": item2, "styles": "romantic"}}}},
                              "#key=" + KEY),
    }
    work = Path(tempfile.mkdtemp(prefix="formcheck-"))
    root = work / "site"; root.mkdir()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    server = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "--directory", str(root)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.8)
    try:
        for name, (cfg, _) in scenarios.items():
            write_page(name, cfg, root)
        write_page("oldtab_guard_drop", {"sheets": multi}, root, drop_remote=True)
        write_page("upgraded_expand", {"sheets": answered}, root, kit_dir=KIT_ALL)
        write_page("drafts1", {"sheets": blank, "click": "o-wikidata_same_person-yes"}, root)
        write_page("drafts2", {"sheets": answered2}, root)
        write_page("oldtab_drafts2", {"sheets": multi_answered2}, root)
        urls = {name: f"http://127.0.0.1:{port}/{name}.html{h}" for name, (_, h) in scenarios.items()}
        urls["oldtab_guard_drop"] = f"http://127.0.0.1:{port}/oldtab_guard_drop.html#key={KEY}"
        urls["upgraded_expand"] = f"http://127.0.0.1:{port}/upgraded_expand.html#key={KEY}"
        urls["drafts"] = f"http://127.0.0.1:{port}/drafts1.html|http://127.0.0.1:{port}/drafts2.html#key={KEY}"
        urls["oldtab_drafts"] = f"http://127.0.0.1:{port}/drafts1.html|http://127.0.0.1:{port}/oldtab_drafts2.html#key={KEY}"
        r = run_all(urls, work)
    finally:
        server.terminate()
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(KIT, ignore_errors=True)
        shutil.rmtree(KIT_ALL, ignore_errors=True)
    for name, res in r.items():
        if "error" in res:
            check(name, False, res["error"])
    api = f"https://api.github.com/repos/{GH['repo']}/contents/{GH['dir']}/"

    s = r["save"]
    if "error" not in s:
        puts = [e for e in s["log"] if e["method"] == "PUT"]
        gets = [e for e in s["log"] if e["method"] == "GET"]
        check("save", not s["noclick"], "answer button found and clicked")
        check("save", sorted(e["url"].split("?")[0] for e in gets) == [api + "composers_sheet.tsv", api + "works_sheet.tsv"]
              and all("?ref=main" in e["url"] for e in gets), "loads both sheets from main before the first commit")
        check("save", len(puts) == 1 and puts[0]["url"] == api + "composers_sheet.tsv",
              f"exactly one PUT, to composers_sheet.tsv (got {len(puts)}: {[p['url'].split('/')[-1] for p in puts]})")
        check("save", all(e["auth"] == "Bearer " + KEY for e in s["log"]), "every request carries the key as Bearer")
        if puts:
            body = puts[0]["body"]
            check("save", body.get("sha") == "sha0-composers_sheet.tsv" and body.get("branch") == "main",
                  "PUT sends the loaded sha and branch main")
            check("save", body.get("message", "").startswith("S01: "), "commit message names the annotator")
            text = base64.b64decode(body["content"]).decode("utf-8")
            new, old = text.split("\n"), sheets["composers_sheet.tsv"].split("\n")
            check("save", new[0] == old[0], "TSV header identical to the kit sheet's")
            diff = [i for i, (a, b) in enumerate(zip(new, old)) if a != b]
            check("save", len(new) == len(old) and len(diff) == 1, f"exactly one row changed (changed rows: {len(diff)})")
            if len(diff) == 1:
                cells = dict(zip(new[0].split("\t"), new[diff[0]].split("\t")))
                check("save", cells["wikidata_same_person"] == "yes"
                      and sum(bool(cells[f]) for f in gs.answer_fields("composers", new[0].split("\t"))) == 1,
                      "that row holds the clicked answer and nothing else")
        want = "Saved to GitHub" if not PLANT else "Saved to the moon"
        check("save", s["conn"].startswith(want), f"top bar says '{want} …' (got '{s['conn']}')")
        check("save", "#" not in s["href"] and "goldset.key.r020.S01" in s["ls"], "key moved from the URL into localStorage")
        check("save", s["links"] == ["guide.html", "RULES.html"], "header links to the guide and rules")
        check("save", s["banner"] == "", "no banner")
        check("save", s["dirty"] == [], f"no row left marked after the commit (got {len(s['dirty'])})")

    s = r["nokey"]
    if "error" not in s:
        check("nokey", s["log"] == [], "no request to GitHub without a key")
        check("nokey", "Open this page from your personal link" in s["banner"], "banner asks for the personal link")
        check("nokey", s["conn"] == "Saving in this browser", f"top bar: '{s['conn']}'")
        check("nokey", "o-wikidata_same_person-yes" in s["pressed"], "the answer is kept in the browser")
        check("nokey", s["dirty"] == ["answers/" + item1], "the answer is marked to send once the key arrives")

    s = r["badkey"]
    if "error" not in s:
        check("badkey", not [e for e in s["log"] if e["method"] == "PUT"], "no PUT after a 401")
        check("badkey", "key in your link doesn't work" in s["banner"], "banner says the key doesn't work")
        check("badkey", s["conn"] == "Not saving to GitHub", f"top bar: '{s['conn']}'")
        check("badkey", "o-wikidata_same_person-yes" in s["pressed"], "the answer is kept in the browser")

    s = r["conflict"]
    if "error" not in s:
        seq = [(e["method"], e["url"].split("?")[0].split("/")[-1], e.get("status")) for e in s["log"]]
        tail = seq[2:]
        check("conflict", tail == [("PUT", "composers_sheet.tsv", 409), ("GET", "composers_sheet.tsv", None),
                                   ("GET", "works_sheet.tsv", None), ("PUT", "composers_sheet.tsv", 200)],
              f"409 → load both → one retry (got {tail})")
        check("conflict", s["conn"].startswith("Saved to GitHub"), f"top bar: '{s['conn']}'")

    s = r["conflict_merge"]
    if "error" not in s:
        puts = [e for e in s["log"] if e["method"] == "PUT"]
        check("conflict_merge", len(puts) == 2 and puts[0].get("status") == 409 and puts[1].get("status") == 200,
              f"one 409 then one 200 PUT (got {len(puts)})")
        if len(puts) >= 2:
            text = base64.b64decode(puts[1]["body"]["content"]).decode("utf-8")
            lines = text.split("\n")
            r1 = dict(zip(lines[0].split("\t"), lines[1].split("\t")))
            r2 = dict(zip(lines[0].split("\t"), lines[2].split("\t")))
            check("conflict_merge", r1.get("wikidata_same_person") == "yes" and r2.get("wikidata_same_person") == "no",
                  "retried PUT keeps local row 1 and remote row 2")
        check("conflict_merge", s["conn"].startswith("Saved to GitHub"), f"top bar: '{s['conn']}'")

    s = r["loadback"]
    if "error" not in s:
        check("loadback", "o-wikidata_same_person-no" in s["pressed"], "an answer from the repository shows in a new browser")
        check("loadback", not [e for e in s["log"] if e["method"] == "PUT"], "nothing committed when nothing changed")
        check("loadback", s["conn"] == "Connected to GitHub", f"top bar: '{s['conn']}'")

    s = r["quotes"]
    if "error" not in s:
        check("quotes", s["notes"] == 'says "maybe" here', f"a quoted note loads unquoted (got {s['notes']!r})")
        check("quotes", not [e for e in s["log"] if e["method"] == "PUT"], "the form writes it back byte for byte (no PUT)")

    s = r["ratelimit"]
    if "error" not in s:
        check("ratelimit", s["banner"] == "", "a rate limit shows no key banner")
        check("ratelimit", s["conn"] == "Not saved to GitHub yet, retrying", f"top bar: '{s['conn']}'")

    s = r["ratelimit2"]
    if "error" not in s:
        puts = [e for e in s["log"] if e["method"] == "PUT"]
        check("ratelimit2", len(puts) == 1, f"exactly 1 PUT (backoff not cut short; got {len(puts)})")
        check("ratelimit2", s["dirty"] == ["answers/" + item1], "the row stays marked after the failed push")

    s = r["ratelimit3"]
    if "error" not in s:
        puts = [e for e in s["log"] if e["method"] == "PUT"]
        check("ratelimit3", len(puts) == 1, f"an edit during a failing PUT doesn't cut the backoff short (got {len(puts)} PUTs)")
        check("ratelimit3", s["dirty"] == ["answers/" + item1], "the row stays marked after the failed push")

    s = r["editduringput"]
    if "error" not in s:
        st = [e.get("status") for e in s["log"] if e["method"] == "PUT"]
        check("editduringput", st == [200, 500], f"one PUT succeeds, the next fails (got {st})")
        check("editduringput", s["dirty"] == ["answers/" + item1], "an edit made during the successful PUT stays marked")

    s = r["othertab"]
    if "error" not in s:
        puts = [e for e in s["log"] if e["method"] == "PUT"]
        check("othertab", len(puts) == 1, f"one PUT (got {len(puts)})")
        if puts:
            lines = base64.b64decode(puts[0]["body"]["content"]).decode("utf-8").split("\n")
            r1 = dict(zip(lines[0].split("\t"), lines[1].split("\t")))
            r2 = dict(zip(lines[0].split("\t"), lines[2].split("\t")))
            check("othertab", r1.get("wikidata_same_person") == "yes" and r2.get("wikidata_same_person") == "no",
                  "PUT holds this tab's row 1 and the other tab's row 2")
        check("othertab", s["dirty"] == [], f"no row left marked after the commit (got {len(s['dirty'])})")

    s = r["othertab_late"]
    if "error" not in s:
        check("othertab_late", s["dirty"] == ["answers/" + item2], "a row stored after the push read storage stays marked")

    s = r["hideunflushed"]
    if "error" not in s:
        puts = [e for e in s["log"] if e["method"] == "PUT"]
        check("hideunflushed", bool(puts) and puts[0]["keepalive"], "the first PUT goes out on hide, with keepalive")
        if puts:
            lines = base64.b64decode(puts[0]["body"]["content"]).decode("utf-8").split("\n")
            r1 = dict(zip(lines[0].split("\t"), lines[1].split("\t")))
            check("hideunflushed", r1.get("wikidata_same_person") == "yes", "that PUT holds the unflushed edit")
        check("hideunflushed", s["dirty"] == [], f"no row left marked (got {len(s['dirty'])})")

    s = r["drafts"]
    if "error" not in s:
        puts = [e for e in s["log"] if e["method"] == "PUT"]
        check("drafts", len(puts) == 1 and puts[0]["url"] == api + "composers_sheet.tsv",
              f"exactly one PUT to composers_sheet.tsv (got {len(puts)})")
        if puts:
            body = puts[0]["body"]
            check("drafts", item1 in body.get("message", ""), "commit message names row 1's item")
            text = base64.b64decode(body["content"]).decode("utf-8")
            lines = text.split("\n")
            r1 = dict(zip(lines[0].split("\t"), lines[1].split("\t")))
            r2 = dict(zip(lines[0].split("\t"), lines[2].split("\t")))
            check("drafts", r1.get("wikidata_same_person") == "yes" and r2.get("wikidata_same_person") == "no",
                  "PUT holds draft row 1 and remote row 2")
        check("drafts", s["dirty"] == [], f"no row left marked after the commit (got {len(s['dirty'])})")

    multi_lines = multi_sheets["composers_sheet.tsv"].split("\n")

    s = r["oldtab_boot"]
    if "error" not in s:
        puts = [e for e in s["log"] if e["method"] == "PUT"]
        check("oldtab_boot", len(puts) == 0, f"zero-click boot against 5-package remote makes 0 PUTs (got {len(puts)})")
        check("oldtab_boot", s["conn"] == "Connected to GitHub", f"top bar: '{s['conn']}'")
        check("oldtab_boot", s["banner"] == "", f"no banner (got '{s['banner']}')")

    s = r["oldtab_edit"]
    if "error" not in s:
        puts = [e for e in s["log"] if e["method"] == "PUT"]
        check("oldtab_edit", len(puts) == 1 and puts[0]["url"] == api + "composers_sheet.tsv",
              f"exactly one PUT to composers_sheet.tsv (got {len(puts)})")
        if puts:
            new = base64.b64decode(puts[0]["body"]["content"]).decode("utf-8").split("\n")
            check("oldtab_edit", len(new) == len(multi_lines) and new[0] == multi_lines[0],
                  f"keeps full remote row count and header ({len(new)} vs {len(multi_lines)})")
            r1 = dict(zip(new[0].split("\t"), new[1].split("\t")))
            check("oldtab_edit", r1.get("wikidata_same_person") == "yes", "row 1 holds the clicked answer")
            check("oldtab_edit", new[pkg1_n + 1:] == multi_lines[pkg1_n + 1:],
                  "all extra remote rows (packages 2-5) preserved byte for byte")
        check("oldtab_edit", s["dirty"] == [], f"no row left marked (got {len(s['dirty'])})")
        check("oldtab_edit", s["conn"].startswith("Saved to GitHub"), f"top bar: '{s['conn']}'")
        check("oldtab_edit", s["banner"] == "", "no banner")

    s = r["oldtab_refocus"]
    if "error" not in s:
        gets = [e for e in s["log"] if e["method"] == "GET"]
        puts = [e for e in s["log"] if e["method"] == "PUT"]
        check("oldtab_refocus", len(gets) == 4, f"reloaded both sheets on refocus (got {len(gets)} GETs)")
        check("oldtab_refocus", len(puts) == 0, f"0 PUTs on refocus against expanded remote (got {len(puts)})")
        check("oldtab_refocus", s["conn"] == "Connected to GitHub" and s["banner"] == "",
              f"stays connected without banner (conn='{s['conn']}')")

    s = r["oldtab_conflict_expand"]
    if "error" not in s:
        puts = [e for e in s["log"] if e["method"] == "PUT"]
        check("oldtab_conflict_expand", len(puts) == 2 and puts[0].get("status") == 409 and puts[1].get("status") == 200,
              f"409 then 200 retry (got {[p.get('status') for p in puts]})")
        if len(puts) >= 2:
            new = base64.b64decode(puts[1]["body"]["content"]).decode("utf-8").split("\n")
            r1 = dict(zip(new[0].split("\t"), new[1].split("\t")))
            check("oldtab_conflict_expand", r1.get("wikidata_same_person") == "yes"
                  and new[pkg1_n + 1:] == multi_lines[pkg1_n + 1:],
                  "retried PUT keeps local row 1 and all expanded remote rows byte for byte")
        check("oldtab_conflict_expand", s["conn"].startswith("Saved to GitHub"), f"top bar: '{s['conn']}'")

    s = r["oldtab_other_dirty"]
    if "error" not in s:
        puts = [e for e in s["log"] if e["method"] == "PUT"]
        check("oldtab_other_dirty", len(puts) == 1, f"one PUT (got {len(puts)})")
        check("oldtab_other_dirty", s["dirty"] == ["answers/" + item_extra],
              f"other-package dirty marker left untouched (got {len(s['dirty'])} markers)")

    s = r["oldtab_guard_cols"]
    if "error" not in s:
        puts = [e for e in s["log"] if e["method"] == "PUT"]
        check("oldtab_guard_cols", len(puts) == 0, f"0 PUTs when remote columns differ (got {len(puts)})")
        check("oldtab_guard_cols", "Reload the page" in s["banner"] and "different columns" in s["banner"],
              f"reload banner shown (got '{s['banner']}')")
        check("oldtab_guard_cols", s["conn"] == "Not saving to GitHub", f"top bar: '{s['conn']}'")
        check("oldtab_guard_cols", "o-wikidata_same_person-yes" in s["pressed"] and s["dirty"] == ["answers/" + item1],
              "edit stays in browser and remains marked dirty")
        check("oldtab_guard_cols", s["answers"].get(item2, {}).get("styles") == "romantic",
              "pre-existing shared localStorage answers not clobbered by mismatched-column load")

    s = r["oldtab_boot_quirks"]
    if "error" not in s:
        puts = [e for e in s["log"] if e["method"] == "PUT"]
        check("oldtab_boot_quirks", len(puts) == 0,
              f"0 PUTs on CRLF + trailing blank line + remote metadata/space quirks (got {len(puts)})")
        check("oldtab_boot_quirks", s["conn"] == "Connected to GitHub" and s["banner"] == "",
              f"connected cleanly (conn='{s['conn']}')")

    s = r["oldtab_drafts"]
    if "error" not in s:
        puts = [e for e in s["log"] if e["method"] == "PUT"]
        check("oldtab_drafts", len(puts) == 1 and puts[0]["url"] == api + "composers_sheet.tsv",
              f"exactly one PUT to composers_sheet.tsv (got {len(puts)})")
        if puts:
            new = base64.b64decode(puts[0]["body"]["content"]).decode("utf-8").split("\n")
            r1 = dict(zip(new[0].split("\t"), new[1].split("\t")))
            r2 = dict(zip(new[0].split("\t"), new[2].split("\t")))
            check("oldtab_drafts", r1.get("wikidata_same_person") == "yes" and r2.get("wikidata_same_person") == "no"
                  and new[pkg1_n + 1:] == multi_lines[pkg1_n + 1:],
                  "PUT merges local draft row 1, remote row 2 and packages 2-5 byte for byte")
        check("oldtab_drafts", s["dirty"] == [], f"no row left marked after commit (got {len(s['dirty'])})")

    s = r["upgraded_expand"]
    if "error" not in s:
        puts = {e["url"].split("/")[-1]: e for e in s["log"] if e["method"] == "PUT"}
        check("upgraded_expand", set(puts) == {"composers_sheet.tsv", "works_sheet.tsv"},
              f"expands both sheets cleanly (PUTs: {sorted(puts)})")
        if "composers_sheet.tsv" in puts:
            c_new = base64.b64decode(puts["composers_sheet.tsv"]["body"]["content"]).decode("utf-8").split("\n")
            r1 = dict(zip(c_new[0].split("\t"), c_new[1].split("\t")))
            check("upgraded_expand", len(c_new) == len(multi_lines)
                  and r1.get("wikidata_same_person") == "no" and r1.get("notes") == "given elsewhere",
                  f"composers expanded to {len(c_new) - 2} rows keeping package-1 answers")
        if "works_sheet.tsv" in puts:
            w_new = base64.b64decode(puts["works_sheet.tsv"]["body"]["content"]).decode("utf-8").split("\n")
            check("upgraded_expand", len(w_new) == len(multi_sheets["works_sheet.tsv"].split("\n")),
                  f"works expanded to {len(w_new) - 2} rows")
        check("upgraded_expand", s["conn"] == "Connected to GitHub" and s["banner"] == "",
              f"connected without banner (conn='{s['conn']}', banner='{s['banner']}')")

    s = r["oldtab_guard_drop"]
    if "error" not in s:
        puts = [e for e in s["log"] if e["method"] == "PUT"]
        check("oldtab_guard_drop", len(puts) == 0, f"drop guard blocks truncating PUT (got {len(puts)} PUTs)")
        check("oldtab_guard_drop", "Reload the page" in s["banner"] and "drop rows" in s["banner"],
              f"reload banner explains dropped rows (got '{s['banner']}')")
        check("oldtab_guard_drop", s["conn"] == "Not saving to GitHub", f"top bar: '{s['conn']}'")

    print(f"{FAILS} failure(s)")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
