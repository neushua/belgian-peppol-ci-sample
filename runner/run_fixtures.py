#!/usr/bin/env python3
"""Belgian Peppol CI sample runner - Neushua Studio (MIT).

Validates the synthetic fixtures against the pinned, checksum-verified upstream
Peppol BIS Billing 3.0 rules (UBL 2.1 XSD + CEN and Peppol Schematron) and compares
the outcome with expectations.json.

Exit codes:
  0  every fixture outcome matches expectations.json (5/5)
  1  at least one expectation mismatch (a real regression signal)
  2  setup error: missing/bad dependency, checksum mismatch, malformed fixture or
     manifest, validator crash, or no report produced

The validator's own process status is never treated as a business-rule result.
Validation is fully local: DTDs, external entities and network access are disabled.
"""
import argparse
import hashlib
import json
import os
import sys
import time
import zipfile
from xml.sax.saxutils import escape, quoteattr

EXIT_OK, EXIT_MISMATCH, EXIT_SETUP = 0, 1, 2
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
NS = {
    "inv": "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
    "cn": "urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2",
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
    "svrl": "http://purl.oclc.org/dsdl/svrl",
}
XSD_BY_ROOT = {"Invoice": "UBL-Invoice-2.1.xsd", "CreditNote": "UBL-CreditNote-2.1.xsd"}
SCH_LAYERS = [("CEN", "CEN-EN16931-UBL.sch"), ("PEPPOL", "PEPPOL-EN16931-UBL.sch")]


class SetupError(Exception):
    pass


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_lock(path):
    entries = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split()
                if len(parts) != 3 or len(parts[0]) != 64:
                    raise SetupError("malformed checksums.lock line: " + line)
                entries[parts[1]] = parts[0]
    except OSError as e:
        raise SetupError("cannot read checksums.lock: %s" % e)
    for need in ["UBL-2.1.zip", "schxslt-1.10.1.jar"] + [f for _, f in SCH_LAYERS]:
        if need not in entries:
            raise SetupError("checksums.lock lacks an entry for " + need)
    return entries


def verify_deps(dep_dir, lock):
    for name, want in lock.items():
        p = os.path.join(dep_dir, name)
        if not os.path.isfile(p):
            raise SetupError("missing dependency %s (run runner/fetch-deps.sh)" % p)
        got = sha256(p)
        if got != want:
            raise SetupError("checksum mismatch for %s: expected %s got %s" % (name, want, got))


def hardened_parser(**kw):
    from lxml import etree
    return etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False,
                           dtd_validation=False, huge_tree=False, remove_comments=False, **kw)


def prepare(dep_dir, lock):
    """Unpack verified archives and compile Schematron once per checksum."""
    from lxml import etree
    from saxonche import PySaxonProcessor

    work = os.path.join(dep_dir, "work-" + lock["UBL-2.1.zip"][:12] + "-" + lock["schxslt-1.10.1.jar"][:12])
    xsd_dir = os.path.join(work, "ubl")
    if not os.path.isfile(os.path.join(xsd_dir, "xsd", "maindoc", "UBL-Invoice-2.1.xsd")):
        with zipfile.ZipFile(os.path.join(dep_dir, "UBL-2.1.zip")) as z:
            for m in z.namelist():
                if m.startswith("xsd/") and ".." not in m:
                    z.extract(m, xsd_dir)
    sx_dir = os.path.join(work, "schxslt")
    if not os.path.isfile(os.path.join(sx_dir, "xslt", "2.0", "pipeline-for-svrl.xsl")):
        with zipfile.ZipFile(os.path.join(dep_dir, "schxslt-1.10.1.jar")) as z:
            for m in z.namelist():
                if m.startswith("xslt/") and ".." not in m:
                    z.extract(m, sx_dir)

    schemas = {}
    for root, fname in XSD_BY_ROOT.items():
        p = os.path.join(xsd_dir, "xsd", "maindoc", fname)
        schemas[root] = etree.XMLSchema(etree.parse(p, hardened_parser()))

    proc = PySaxonProcessor(license=False)
    xp = proc.new_xslt30_processor()
    compiler = xp.compile_stylesheet(stylesheet_file=os.path.join(sx_dir, "xslt", "2.0", "pipeline-for-svrl.xsl"))
    if compiler is None:
        raise SetupError("SchXslt compiler failed to load")
    layers = []
    for layer, fname in SCH_LAYERS:
        out = os.path.join(work, "compiled-%s-%s.xsl" % (layer, lock[fname][:16]))
        if not os.path.isfile(out):
            xsl = compiler.transform_to_string(source_file=os.path.join(dep_dir, fname))
            if not xsl or "<xsl:" not in xsl and "transform" not in xsl:
                raise SetupError("Schematron compile produced no stylesheet for " + fname)
            with open(out + ".part", "w", encoding="utf-8") as fh:
                fh.write(xsl)
            os.replace(out + ".part", out)
        exe = xp.compile_stylesheet(stylesheet_file=out)
        if exe is None:
            raise SetupError("compiled Schematron did not load: " + out)
        layers.append((layer, exe))
    return proc, schemas, layers


def validate(path, proc, schemas, layers):
    from lxml import etree
    raw = open(path, "rb").read()
    try:
        doc = etree.fromstring(raw, hardened_parser()).getroottree()
    except etree.XMLSyntaxError as e:
        raise SetupError("fixture is not well-formed XML: %s (%s)" % (path, e))
    if doc.docinfo.doctype or doc.docinfo.internalDTD is not None or b"<!ENTITY" in raw or b"<!DOCTYPE" in raw:
        raise SetupError("fixture contains a DOCTYPE/entity declaration, refused: " + path)
    root = etree.QName(doc.getroot()).localname
    if root not in schemas:
        raise SetupError("unsupported root element %s in %s" % (root, path))
    schema = schemas[root]
    xsd_ok = schema.validate(doc)
    xsd_errors = ["line %s: %s" % (e.line, e.message) for e in schema.error_log]

    findings = []
    text = raw.decode("utf-8")
    for layer, exe in layers:
        node = proc.parse_xml(xml_text=text)
        svrl = exe.transform_to_string(xdm_node=node)
        if not svrl:
            raise SetupError("no SVRL report from %s layer for %s" % (layer, path))
        rep = etree.fromstring(svrl.encode("utf-8"), hardened_parser())
        for el in rep.iter("{%s}failed-assert" % NS["svrl"], "{%s}successful-report" % NS["svrl"]):
            msg = " ".join("".join(el.itertext()).split())
            findings.append({
                "layer": layer,
                "kind": etree.QName(el).localname,
                "id": el.get("id") or "",
                "flag": (el.get("flag") or "error").lower(),
                "location": el.get("location") or "",
                "message": msg[:300],
            })
    return doc, root, xsd_ok, xsd_errors, findings


def harness(doc, checks):
    fails = []
    for c in checks:
        got = doc.xpath(c["xpath"], namespaces=NS)
        if isinstance(got, list):
            got = [g if isinstance(g, str) else "".join(g.itertext()) for g in got]
            got = got[0] if len(got) == 1 else got
        if "equals" in c and got != c["equals"]:
            fails.append("%s: expected %r got %r" % (c["name"], c["equals"], got))
    return fails


def compare(exp, root, xsd_ok, findings, harness_fails):
    problems = []
    if exp.get("root") and exp["root"] != root:
        problems.append("root: expected %s got %s" % (exp["root"], root))
    want_xsd = exp.get("xsd", "pass")
    if (want_xsd == "pass") != xsd_ok:
        problems.append("xsd: expected %s got %s" % (want_xsd, "pass" if xsd_ok else "fail"))
    fatal = sorted({f["id"] for f in findings if f["flag"] == "fatal"})
    warn = sorted({f["id"] for f in findings if f["flag"] == "warning"})
    missing = sorted(set(exp.get("required_fatal", [])) - set(fatal))
    if missing:
        problems.append("required fatal rule(s) not raised: " + ", ".join(missing))
    if fatal != sorted(exp.get("fatal", [])):
        problems.append("fatal set changed: expected %s got %s" % (sorted(exp.get("fatal", [])), fatal))
    if warn != sorted(exp.get("warnings", [])):
        problems.append("warning set changed: expected %s got %s" % (sorted(exp.get("warnings", [])), warn))
    problems.extend("harness check failed: " + h for h in harness_fails)
    return fatal, warn, problems


def write_reports(out_dir, report):
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "results.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
        fh.write("\n")
    cases = report.get("cases", [])
    fails = sum(1 for c in cases if c["status"] == "mismatch")
    errs = sum(1 for c in cases if c["status"] == "error") + (1 if report.get("setup_error") else 0)
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<testsuite name="belgian-peppol-ci-sample" tests=%s failures="%d" errors="%d" time="%.3f">'
             % (quoteattr(str(max(len(cases), 1))), fails, errs, report.get("seconds", 0.0))]
    if report.get("setup_error"):
        lines.append('  <testcase classname="setup" name="dependencies"><error message=%s/></testcase>'
                     % quoteattr(report["setup_error"]))
    for c in cases:
        lines.append('  <testcase classname="fixtures" name=%s>' % quoteattr(c["file"]))
        if c["status"] == "mismatch":
            lines.append('    <failure message=%s>%s</failure>' % (quoteattr("; ".join(c["problems"])), escape("\n".join(c["problems"]))))
        elif c["status"] == "error":
            lines.append('    <error message=%s/>' % quoteattr(c.get("error", "")))
        lines.append('    <system-out>%s</system-out>' % escape("fatal=%s warnings=%s" % (c.get("fatal"), c.get("warnings"))))
        lines.append("  </testcase>")
    lines.append("</testsuite>")
    with open(os.path.join(out_dir, "junit.xml"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--deps", default=os.environ.get("PEPPOL_VALIDATOR_DIR", "/tmp/peppol-validator"))
    ap.add_argument("--expectations", default=os.path.join(ROOT, "expectations.json"))
    ap.add_argument("--lock", default=os.path.join(ROOT, "checksums.lock"))
    ap.add_argument("--fixtures", default=os.path.join(ROOT, "fixtures"))
    ap.add_argument("--out", default=os.path.join(ROOT, "reports"))
    args = ap.parse_args()

    t0 = time.time()
    report = {"tool": "belgian-peppol-ci-sample runner", "cases": []}
    try:
        try:
            with open(args.expectations, encoding="utf-8") as fh:
                manifest = json.load(fh)
            expected = manifest["fixtures"]
            if not isinstance(expected, list) or not expected:
                raise ValueError("fixtures list is empty")
        except (OSError, ValueError, KeyError) as e:
            raise SetupError("malformed expectations.json: %s" % e)
        lock = read_lock(args.lock)
        verify_deps(args.deps, lock)
        report["dependencies"] = {k: v for k, v in sorted(lock.items())}
        try:
            proc, schemas, layers = prepare(args.deps, lock)
        except SetupError:
            raise
        except Exception as e:  # validator crash during setup
            raise SetupError("validator setup failed: %r" % e)
    except SetupError as e:
        report["setup_error"] = str(e)
        report["exit_code"] = EXIT_SETUP
        report["seconds"] = round(time.time() - t0, 3)
        write_reports(args.out, report)
        print("SETUP ERROR: %s" % e, file=sys.stderr)
        return EXIT_SETUP

    on_disk = sorted(f for f in os.listdir(args.fixtures) if f.endswith(".xml"))
    listed = sorted(e["file"] for e in expected)
    exit_code = EXIT_OK
    if on_disk != listed:
        report["setup_error"] = "fixtures/ does not match expectations.json: disk=%s manifest=%s" % (on_disk, listed)
        exit_code = EXIT_SETUP
    for exp in expected:
        case = {"file": exp["file"]}
        try:
            doc, root, xsd_ok, xsd_errors, findings = validate(os.path.join(args.fixtures, exp["file"]), proc, schemas, layers)
            fatal, warn, problems = compare(exp, root, xsd_ok, findings, harness(doc, exp.get("harness_checks", [])))
            case.update({"root": root, "xsd": "pass" if xsd_ok else "fail", "xsd_errors": xsd_errors,
                         "fatal": fatal, "warnings": warn, "findings": findings,
                         "status": "match" if not problems else "mismatch", "problems": problems})
            if problems and exit_code == EXIT_OK:
                exit_code = EXIT_MISMATCH
        except SetupError as e:
            case.update({"status": "error", "error": str(e)})
            exit_code = EXIT_SETUP
        except Exception as e:
            case.update({"status": "error", "error": "validator crash: %r" % e})
            exit_code = EXIT_SETUP
        report["cases"].append(case)
        tag = {"match": "PASS", "mismatch": "MISMATCH", "error": "ERROR"}[case["status"]]
        print("%-9s %-38s xsd=%-4s fatal=%s warnings=%s" % (tag, exp["file"], case.get("xsd", "-"), case.get("fatal", "-"), case.get("warnings", "-")))
        for p in case.get("problems", []) + ([case["error"]] if "error" in case else []):
            print("          - " + p)
    matched = sum(1 for c in report["cases"] if c["status"] == "match")
    report["summary"] = "%d/%d fixtures match" % (matched, len(expected))
    report["exit_code"] = exit_code
    report["seconds"] = round(time.time() - t0, 3)
    write_reports(args.out, report)
    print(report["summary"] + " (exit %d)" % exit_code)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
