#!/usr/bin/env python3
"""
a2tool - Flash- und Versuchsstand-Werkzeug fuer die Motorsteuergeraete des Audi A2
(Marelli 4MV / BBY, Bosch MED7.5.11 / BAD; ME7.1.1 als Referenz).

Werkstatt (Ablage je Steuergeraet, Originale schreibgeschuetzt):
  a2tool geraet anlegen NAME --profil 4mv|med7 [--notiz TEXT]
  a2tool geraet liste | geraet zeige NAME
  a2tool import NAME DATEI [--art flash|eeprom] [--notiz TEXT]

Versuchsstaende (reproduzierbar aus Basis + Aenderungsliste):
  a2tool stand neu NAME STAND --basis o1|s2 [--patch ADR=W[,W..]]... [--uebernahme DATEI:VON-BIS]...
                   [--notiz TEXT] [--ohne-pruefsumme] [--me7sum-ok]
  a2tool stand liste NAME | stand zeige NAME STAND | stand diff NAME A B
  a2tool stand sgo NAME STAND [--vorlage oN] [--experimentell]

OBD (K-Line, KKL-Kabel) - Programmier-Session, SA2-Login, Download per SGO:
  a2tool obd lesen   NAME --port P [--groesse 0x80000]           (4MV: Bootloader-Upload)
  a2tool obd flashen NAME STAND --port P [--trocken] [--pruefen] [--adressiert]
  a2tool obd zurueck NAME --port P [--trocken]                    (Original zurueckspielen)

Bootmode (nur ME7/MED7, ME7BootTool):
  a2tool boot lesen    NAME --port P
  a2tool boot schreiben NAME STAND --port P                       (mit Rueckleseprobe)

Einzelwerkzeuge:
  a2tool sgo info DATEI
  a2tool sgo entpacken DATEI AUS.bin [--profil 4mv|med7|me7]
  a2tool sgo bauen VORLAGE.sgo IMAGE.bin AUS.sgo [--patch ADR=W..]   (4MV: Pruefsumme wird korrigiert)
  a2tool selbsttest [--dateien ORDNER]
  a2tool umgebung                     (was ist installiert, was fehlt)
  python3 a2gui.py                    (grafische Oberflaeche)

Diagnose (Ident, Fehlerspeicher, EEPROM) weiter mit med7toolbox.py / med7diag.py.
Lizenz: GPL-3.0-or-later
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from a2ecu import checksums, flash, profiles, sa2, sgo as sgomod, sim, werkstatt  # noqa: E402
from a2ecu.werkstatt import Geraet, WerkstattError  # noqa: E402

ROOT = os.environ.get("A2ECU_WERKSTATT", os.path.join(os.getcwd(), "werkstatt"))


def say(t=""):
    print(t, flush=True)


def ok(t):
    say("  OK     " + t)


def warn(t):
    say("  WARN   " + t)


def fail(t):
    say("  FEHLER " + t)


def confirm(prompt, assume=False):
    if assume:
        return True
    try:
        return input(f"  {prompt} [j/N] ").strip().lower() in ("j", "ja", "y", "yes")
    except EOFError:
        return False


def confirm_word(prompt, word):
    try:
        return input(f"  {prompt}\n  Zum Fortfahren '{word}' eintippen: ").strip() == word
    except EOFError:
        return False


def progress_printer(label):
    t0 = time.monotonic()

    def f(done, total):
        dt = time.monotonic() - t0
        rest = (total - done) / (done / dt) if done and dt > 0 else 0
        print(f"\r  {label}: {done}/{total} Byte ({100 * done // max(total, 1):3d} %), noch ca. {rest / 60:4.1f} min",
              end="", flush=True)
        if done >= total:
            print()
    return f


def port_of(args):
    p = args.port or os.environ.get("A2ECU_PORT")
    if not p and os.path.exists("med7toolbox.json"):
        with open("med7toolbox.json") as f:
            p = json.load(f).get("port")
    if not p:
        raise WerkstattError("Kein Port: --port /dev/ttyUSB0 oder A2ECU_PORT setzen")
    return p


# =========================================================================== Geraet / Import

def cmd_geraet(a):
    if a.aktion == "anlegen":
        g = Geraet.anlegen(ROOT, a.name, a.profil, a.notiz or "")
        ok(f"Geraet {g.name} ({g.profile.title}) angelegt in {g.root}")
    elif a.aktion == "liste":
        if not os.path.isdir(ROOT):
            say("  (noch keine Werkstatt)")
            return
        for n in sorted(os.listdir(ROOT)):
            try:
                g = Geraet(ROOT, n)
            except WerkstattError:
                continue
            im = g.meta.get("im_steuergeraet") or {}
            say(f"  {n:20s} {g.profile.key:5s} Originale {len(g.meta['originale'])}, Staende {len(g.staende())}, "
                f"im Steuergeraet: {im.get('stand', '?')}")
    elif a.aktion == "zeige":
        g = Geraet(ROOT, a.name)
        p = g.profile
        say(f"\n{g.name}: {p.title}\n  {p.hw_hint}\n  OBD-Flashen: {p.obd_flash}\n  OBD-Lesen: {p.obd_read}")
        say(f"  Bootbereich (geschuetzt): 0x{p.protected[0]:06X}-0x{p.protected[1]:06X}")
        say("  Originale:")
        for o in g.meta["originale"]:
            say(f"    {o['id']:4s} {o['art']:14s} {o['groesse']:8d} Byte  {o['sha256'][:16]}  {o['datei']}")
        say("  Staende:")
        for s in g.staende():
            say(f"    {s['id']:4s} {s['name']:20s} Basis {s['basis']:4s} {len(s['aenderungen'])} Aenderung(en), "
                f"SGO {'ja' if s['sgo'] else 'nein'}, geflasht {len(s['geflasht'])}x")
        im = g.meta.get("im_steuergeraet")
        say(f"  Zuletzt erfolgreich im Steuergeraet: {im['stand']} seit {im['seit']} ({im['methode']})" if im
            else "  Zuletzt im Steuergeraet: unbekannt")
        rw_ok, rw = g.rueckweg()
        (ok if rw_ok else warn)("Rueckweg: " + rw)
        for n in p.notes:
            say("  - " + n)


def cmd_import(a):
    g = Geraet(ROOT, a.name)
    for r in g.importieren(a.datei, a.art, a.notiz or ""):
        ok(f"{r['id']}: {r['art']}, {r['groesse']} Byte, SHA {r['sha256'][:16]}")
        if r["art"] == "flash" and g.profile.rom_checksum == "4mv":
            img = g.read_original(r["id"])
            (ok if checksums.mv4_check(img) else warn)("4MV-ROM-Pruefsumme " +
                                                        ("stimmt" if checksums.mv4_check(img) else "STIMMT NICHT"))


# =========================================================================== Staende

def cmd_stand(a):
    g = Geraet(ROOT, a.name)
    if a.aktion == "neu":
        s = g.stand_neu(a.stand, a.basis, a.patch or [], a.uebernahme or [], a.notiz or "",
                        a.ohne_pruefsumme, a.me7sum_ok)
        ok(f"Stand {s['id']} '{s['name']}' aus {s['basis']}: {len(s['aenderungen'])} Aenderung(en), "
           f"Pruefsumme {s['pruefsumme']['status']}, SHA {s['sha256'][:16]}")
        for ch in s["aenderungen"]:
            say("    " + json.dumps(ch, ensure_ascii=False))
    elif a.aktion == "liste":
        for s in g.staende():
            say(f"  {s['id']:4s} {s['name']:20s} {s['erstellt']}  Basis {s['basis']:4s}  {s['notiz']}")
    elif a.aktion == "zeige":
        say(json.dumps(g.stand(a.stand), indent=2, ensure_ascii=False))
    elif a.aktion == "diff":
        ia, ib = g.basis_image(a.stand), g.basis_image(a.b)
        _, lines = werkstatt.diff(ia, ib, g.profile.image_base)
        for line in lines:
            say("  " + line)
    elif a.aktion == "sgo":
        s = g.stand(a.stand)
        path, new = g.stand_sgo(s, a.vorlage, a.experimentell)
        ok(f"SGO {s['sgo']['art']}: {path}")
        for b in new.blocks:
            say(f"    Block 0x{b.start:06X}-0x{b.end:06X} Format 0x{b.fmt:02X} Summe {b.checksum:04X}")
        if "EXPERIMENTELL" in s["sgo"]["art"]:
            warn("Blockaufteilung ist nicht durch eine echte SGO belegt - nur mit Fallnetz (Bootmode) testen")


# =========================================================================== OBD

def _preflight(g, s, allow_experimental):
    p = g.profile
    rw_ok, rw = g.rueckweg()
    (ok if rw_ok else fail)("Rueckweg: " + rw)
    if not rw_ok:
        raise WerkstattError("Ohne Original wird nicht geflasht")
    if not s.get("sgo"):
        raise WerkstattError(f"Stand {s['id']} hat noch keine SGO: a2tool stand sgo {g.name} {s['id']}")
    path = os.path.join(g.root, "staende", s["ordner"], s["sgo"]["datei"])
    with open(path, "rb") as f:
        raw = f.read()
    if werkstatt.sha256(raw) != s["sgo"]["sha256"]:
        raise WerkstattError("SGO-Datei des Stands wurde veraendert")
    x = sgomod.Sgo.parse(raw)
    img = g.stand_image(s)
    back = x.image(p.image_base, p.image_size)
    for b in x.blocks:
        o = b.start - p.image_base
        if bytes(back[o:o + b.size]) != img[o:o + b.size]:
            raise WerkstattError("SGO und Stand-Image stimmen nicht ueberein")
        if b.checksum != sgomod.default_block_checksum(img[o:o + b.size], b):
            raise WerkstattError(f"Blockpruefsumme 0x{b.start:06X} stimmt nicht")
    ok(f"SGO geprueft: {x.name}, {len(x.blocks)} Block/Bloecke, entspricht Stand {s['id']}")
    if p.rom_checksum == "4mv" and not checksums.mv4_check(img):
        raise WerkstattError("4MV-ROM-Pruefsumme des Stands stimmt nicht")
    if "belegt (" not in p.obd_flash or p.obd_flash.startswith("teilweise") or "EXPERIMENTELL" in s["sgo"]["art"]:
        warn(f"OBD-Flashen fuer {p.key}: {p.obd_flash}; SGO: {s['sgo']['art']}")
        if not allow_experimental:
            raise WerkstattError("Nicht belegter Ablauf - nur mit --experimentell und Fallnetz Bootmode")
    return x, img


def cmd_obd(a):
    g = Geraet(ROOT, a.name)
    p = g.profile
    if a.aktion == "lesen":
        if p.key != "4mv":
            warn("OBD-Lesen ist nur fuer den 4MV im Bootloader belegt; fuer MED7: med7toolbox (o) oder Bootmode")
            if not a.experimentell:
                return
        size = int(a.groesse, 0) if a.groesse else p.image_size
        logp = g.protokoll_pfad("obd_lesen")
        log = flash.Logger(logp)
        from a2ecu import kline
        tmpl = g.sgo_vorlage()
        script = sgomod.Sgo.parse(g.read_original(tmpl["id"])).sa2 if tmpl else (
            sa2.SA2_4MV if p.key == "4mv" else sa2.SA2_ME7)
        with kline.Connection(port_of(a), p.kline_addresses, a.adressiert, a.verbose, say) as c:
            ok(f"Verbindung: {c.how}")
            f = flash.VagFlasher(kline.ReconnectingKwp(c, say), p, log, say)
            data = f.read_flash(script, p.image_base, size, progress_printer("Lesen"))
        out = os.path.join(g.root, "protokoll", f"{time.strftime('%Y%m%d_%H%M%S')}_obd_flash.bin")
        with open(out, "wb") as fo:
            fo.write(data)
        ok(f"{len(data)} Byte gelesen, SHA {werkstatt.sha256(data)[:16]} -> {out}")
        if len(data) == p.image_size:
            for r in g.importieren(out, "flash", "OBD gelesen"):
                ok(f"Original {r['id']} (SHA {r['sha256'][:16]})")
        log.close()
        return

    if a.aktion == "zurueck":
        s = g.rueckweg_stand()
        if not s.get("sgo"):
            g.stand_sgo(s, None, a.experimentell)
            s = g.stand(s["id"])
        a.stand = s["id"]

    s = g.stand(a.stand)
    x, img = _preflight(g, s, a.experimentell)
    im = g.meta.get("im_steuergeraet")
    say(f"\n  Ziel:   {g.name} ({p.title})\n  Stand:  {s['id']} '{s['name']}' SHA {s['sha256'][:16]}\n"
        f"  Zuletzt im Steuergeraet: {im['stand'] if im else 'unbekannt'}")
    for b in x.blocks:
        say(f"  Block 0x{b.start:06X}-0x{b.end:06X}: loeschen + schreiben, Summe {b.checksum:04X}")

    if a.trocken:
        start = bytearray(g.basis_image(g.flash_originale()[0]["id"]))
        ecu = sim.Sim4MV(start) if p.key == "4mv" else sim.SimBosch(start, p.image_base, p.protected[1])
        logp = g.protokoll_pfad("trocken")
        log = flash.Logger(logp)
        f = flash.VagFlasher(ecu, p, log, say)
        f.flash_sgo(x)
        same = all(bytes(ecu.mem[b.start - p.image_base:b.start - p.image_base + b.size]) ==
                   img[b.start - p.image_base:b.start - p.image_base + b.size] for b in x.blocks)
        prot = bytes(ecu.mem[p.protected[0] - p.image_base:p.protected[1] - p.image_base + 1]) == \
            start[p.protected[0] - p.image_base:p.protected[1] - p.image_base + 1]
        (ok if same else fail)(f"Trockenlauf gegen Simulation ({type(ecu).__name__}): Speicher = Stand: {same}")
        (ok if prot else fail)(f"Bootbereich unberuehrt: {prot}")
        say(f"  {len(ecu.calls)} Anfragen, Protokoll: {logp}")
        log.close()
        return

    if not confirm_word("Das Steuergeraet wird geloescht und neu beschrieben. Zuendung an, Motor aus, "
                        "Batterie-Ladegeraet angeschlossen?", "FLASHEN"):
        say("  Abgebrochen.")
        return
    from a2ecu import kline
    logp = g.protokoll_pfad("obd_flashen")
    log = flash.Logger(logp)
    result = "abgebrochen"
    f = None
    try:
        with kline.Connection(port_of(a), p.kline_addresses, a.adressiert, a.verbose, say) as c:
            ok(f"Verbindung: {c.how}")
            f = flash.VagFlasher(kline.ReconnectingKwp(c, say), p, log, say)
            f.flash_sgo(x, progress=progress_printer("Download"))
            result = "ok"
            ok("Flashen abgeschlossen, Pruefroutine bestanden")
            if a.pruefen:
                say("  Rueckleseprobe ...")
                f2 = flash.VagFlasher(kline.ReconnectingKwp(c, say), p, log, say)
                data = f2.read_flash(x.sa2, p.image_base, p.image_size, progress_printer("Lesen"))
                same = all(data[b.start - p.image_base:b.start - p.image_base + b.size] ==
                           img[b.start - p.image_base:b.start - p.image_base + b.size] for b in x.blocks)
                (ok if same else fail)(f"Rueckleseprobe: {'identisch' if same else 'ABWEICHUNG'}")
                if not same:
                    result = "rueckleseprobe_abweichung"
    except Exception as e:
        result = f"fehler: {e}"
        fail(str(e))
        say("  Rueckweg: a2tool obd zurueck " + g.name + " --port ...  (Bootloader bleibt erhalten)")
    finally:
        log.close()
        before_erase = f is None or not f.erase_sent
        if result != "ok" and before_erase:
            say("  Abbruch vor dem Loeschen: der Inhalt des Steuergeraets ist unveraendert.")
        g.merke_geflasht(g.stand(s["id"]), "obd", result, logp, unveraendert=(result != "ok" and before_erase))
        say(f"  Protokoll: {logp}\n  Danach Zuendung aus, 10 s warten, Zuendung an.")


# =========================================================================== Bootmode

def cmd_boot(a):
    from a2ecu import boot
    g = Geraet(ROOT, a.name)
    p = g.profile
    if not p.bootmode:
        raise WerkstattError(f"Bootmode fuer {p.key} nicht vorgesehen")
    tool = boot.find_tool(a.tool)
    if not tool:
        raise WerkstattError("ME7BootTool.py nicht gefunden (git clone https://github.com/EcuProg7/C167BootTool.git)")
    port = port_of(a)
    if a.aktion == "lesen":
        out = os.path.join(g.root, "protokoll", f"{time.strftime('%Y%m%d_%H%M%S')}_boot_flash.bin")
        okk, rc = boot.read_flash(port, tool, a.baud, p.image_size, out)
        if not okk:
            raise WerkstattError("Lesen fehlgeschlagen")
        for r in g.importieren(out, "flash", "Bootmode gelesen"):
            ok(f"{r['id']} SHA {r['sha256'][:16]}")
        return
    s = g.stand(a.stand)
    rw_ok, rw = g.rueckweg()
    (ok if rw_ok else fail)("Rueckweg: " + rw)
    if not rw_ok:
        raise WerkstattError("Ohne Original wird nicht geschrieben")
    img_path = os.path.join(g.root, "staende", s["ordner"], "image.bin")
    img = g.stand_image(s)
    if s["pruefsumme"]["status"].startswith("NICHT"):
        warn("Stand mit NICHT korrigierter Pruefsumme")
    if not confirm_word(f"Bootmode: kompletter Flash wird geloescht und mit Stand {s['id']} beschrieben.", "SCHREIBEN"):
        say("  Abgebrochen.")
        return
    okk, out = boot.write_flash(port, tool, a.baud, img_path, say)
    result = "ok" if okk else "fehler"
    if okk:
        rb = os.path.join(g.root, "protokoll", f"{time.strftime('%Y%m%d_%H%M%S')}_boot_rueckleseprobe.bin")
        rok, _ = boot.read_flash(port, tool, a.baud, p.image_size, rb, auto_answer=False)
        same = rok and open(rb, "rb").read() == img
        (ok if same else fail)(f"Rueckleseprobe: {'identisch' if same else 'ABWEICHUNG oder nicht lesbar'}")
        result = "ok" if same else "rueckleseprobe_abweichung"
    logp = g.protokoll_pfad("boot_schreiben")
    with open(logp, "w") as f:
        f.write(json.dumps({"ausgabe": out[-4000:]}, ensure_ascii=False) + "\n")
    g.merke_geflasht(s, "bootmode", result, logp)


# =========================================================================== SGO-Einzelwerkzeuge

def cmd_sgo(a):
    if a.aktion == "info":
        x = sgomod.Sgo.load(a.datei)
        prof = profiles.guess_from_sgo(x)
        say(f"  {x.name}  Version {x.version}  Profil (geschaetzt) {prof}")
        say(f"  SA2 ({len(x.sa2)} Byte): {x.sa2.hex(' ')}")
        try:
            say(f"  SA2-Test: Seed 12345678 -> Key {sa2.run(x.sa2, 0x12345678):08X}")
        except sa2.Sa2Error as e:
            warn(str(e))
        for b in x.blocks:
            pl = x.plain(b)
            okc = sgomod.default_block_checksum(pl, b) == b.checksum
            say(f"  Block 0x{b.start:06X}-0x{b.end:06X} Format 0x{b.fmt:02X} Loeschen 0x{b.erase[0]:06X}-0x{b.erase[1]:06X} "
                f"Summe {b.checksum:04X} {'ok' if okc else 'ABWEICHEND'}")
    elif a.aktion == "entpacken":
        x = sgomod.Sgo.load(a.datei)
        p = profiles.get(a.profil or profiles.guess_from_sgo(x))
        img = x.image(p.image_base, p.image_size)
        with open(a.aus, "wb") as f:
            f.write(img)
        ok(f"{a.aus}: 0x{p.image_base:06X}-0x{p.image_base + p.image_size - 1:06X} ({p.key}), SHA {werkstatt.sha256(bytes(img))[:16]}")
    elif a.aktion == "bauen":
        x = sgomod.Sgo.load(a.vorlage)
        p = profiles.get(a.profil or profiles.guess_from_sgo(x))
        with open(a.image, "rb") as f:
            img = bytearray(f.read())
        for spec in a.patch or []:
            adr, vals = spec.split("=")
            adr = int(adr, 0)
            off = adr - p.image_base if adr >= p.image_base else adr
            vals = bytes(int(v, 0) for v in vals.split(","))
            say(f"  Patch 0x{p.image_base + off:06X}: {img[off:off + len(vals)].hex(' ')} -> {vals.hex(' ')}")
            img[off:off + len(vals)] = vals
        if p.rom_checksum == "4mv":
            old, new = checksums.mv4_fix(img)
            say(f"  4MV-ROM-Pruefsumme {old[0]:04X} -> {new[0]:04X}")
        elif a.patch:
            warn("ME7/MED7: interne Pruefsummen werden nicht korrigiert (ME7Sum)")
        new = x.rebuild(img, p.image_base, sgomod.default_block_checksum)
        with open(a.aus, "wb") as f:
            f.write(new.raw)
        ok(f"{a.aus} SHA {werkstatt.sha256(new.raw)[:16]}" + ("  (identisch mit Vorlage)" if new.raw == x.raw else ""))


# =========================================================================== Selbsttest

def cmd_selbsttest(a):
    import random
    bad = 0

    def check(name, cond):
        nonlocal bad
        (ok if cond else fail)(name)
        bad += 0 if cond else 1

    r = random.Random(7)
    seeds = [r.getrandbits(32) for _ in range(5000)]
    check("SA2 4MV-Skript = Bootloader-Routine 0x1612", all(sa2.run(sa2.SA2_4MV, s) == sa2.ref_4mv(s) for s in seeds))
    check("SA2 ME7-Skript = med7diag compute_key", all(sa2.run(sa2.SA2_ME7, s) == sa2.ref_me7(s) for s in seeds))
    plain = bytes(r.getrandbits(8) for _ in range(4096)) + b"\xff" * 3000 + bytes(range(256)) * 4
    check("BCB-Kodierung umkehrbar", sgomod.bcb_decode(sgomod.bosch_xor(sgomod.bosch_xor(sgomod.bcb_encode(plain))))[0] == plain)
    key = bytes.fromhex("da677839f65b1594")
    check("4MV-Verschluesselung umkehrbar", sgomod.mv4_decode(sgomod.mv4_encode(plain[:4096], key), 4096) == plain[:4096])
    d = a.dateien
    if d and os.path.isdir(d):
        for fn in sorted(os.listdir(d)):
            if fn.lower().endswith(".sgo"):
                x = sgomod.Sgo.load(os.path.join(d, fn))
                p = profiles.get(profiles.guess_from_sgo(x))
                img = x.image(p.image_base, p.image_size)
                check(f"{fn}: Entpacken + Packen byte-genau", x.rebuild(img, p.image_base, sgomod.default_block_checksum).raw == x.raw)
                check(f"{fn}: alle Blockpruefsummen", all(sgomod.default_block_checksum(x.plain(b), b) == b.checksum for b in x.blocks))
                if p.key == "4mv":
                    check(f"{fn}: 4MV-ROM-Pruefsumme", checksums.mv4_check(img))
                    e = sim.Sim4MV(bytearray(img))
                    m = bytearray(img)
                    m[0x60000] ^= 0xFF
                    checksums.mv4_fix(m)
                    flash.VagFlasher(e, p, status=lambda s: None).flash_sgo(x.rebuild(m, 0, sgomod.default_block_checksum))
                    check(f"{fn}: Trockenlauf OBD-Flashen 4MV", bytes(e.mem[0x4000:]) == bytes(m[0x4000:]))
    say(f"\n  {'Alles bestanden' if not bad else f'{bad} Test(s) fehlgeschlagen'}")
    return 1 if bad else 0


# =========================================================================== Umgebung

def cmd_umgebung(a):
    from a2ecu import umgebung
    pkt = umgebung.pruefen()
    for p in pkt:
        mark = {"ok": "OK    ", "fehlt": "FEHLT ", "warn": "WARN  ", "info": "INFO  "}[p.status]
        say(f"  {mark} {p.name:22s} {p.text}")
        if p.status != "ok":
            say(f"         fuer: {p.wofuer};  Abhilfe: {p.abhilfe}")
    f, w = umgebung.zusammenfassung(pkt)
    say(f"\n  {f} fehlend, {w} Warnung(en)")
    return 1 if f else 0


# =========================================================================== main

def build_parser():
    ap = argparse.ArgumentParser(prog="a2tool", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def conn(p):
        p.add_argument("--port")
        p.add_argument("--adressiert", action="store_true", help="KWP-Header mit Adressen 0x10/0xF1")
        p.add_argument("-v", "--verbose", action="store_true")

    p = sub.add_parser("geraet")
    p.add_argument("aktion", choices=["anlegen", "liste", "zeige"])
    p.add_argument("name", nargs="?")
    p.add_argument("--profil", choices=list(profiles.PROFILES))
    p.add_argument("--notiz")
    p.set_defaults(fn=cmd_geraet)

    p = sub.add_parser("import")
    p.add_argument("name")
    p.add_argument("datei")
    p.add_argument("--art", choices=["flash", "eeprom"])
    p.add_argument("--notiz")
    p.set_defaults(fn=cmd_import)

    p = sub.add_parser("stand")
    p.add_argument("aktion", choices=["neu", "liste", "zeige", "diff", "sgo"])
    p.add_argument("name")
    p.add_argument("stand", nargs="?")
    p.add_argument("b", nargs="?")
    p.add_argument("--basis")
    p.add_argument("--patch", action="append")
    p.add_argument("--uebernahme", action="append")
    p.add_argument("--notiz")
    p.add_argument("--ohne-pruefsumme", action="store_true")
    p.add_argument("--me7sum-ok", action="store_true")
    p.add_argument("--vorlage")
    p.add_argument("--experimentell", action="store_true")
    p.set_defaults(fn=cmd_stand)

    p = sub.add_parser("obd")
    p.add_argument("aktion", choices=["lesen", "flashen", "zurueck"])
    p.add_argument("name")
    p.add_argument("stand", nargs="?")
    conn(p)
    p.add_argument("--groesse")
    p.add_argument("--trocken", action="store_true", help="gegen simuliertes Steuergeraet, ohne Hardware")
    p.add_argument("--pruefen", action="store_true", help="nach dem Flashen zuruecklesen und vergleichen")
    p.add_argument("--experimentell", action="store_true")
    p.set_defaults(fn=cmd_obd)

    p = sub.add_parser("boot")
    p.add_argument("aktion", choices=["lesen", "schreiben"])
    p.add_argument("name")
    p.add_argument("stand", nargs="?")
    p.add_argument("--port")
    p.add_argument("--baud", type=int, default=57600)
    p.add_argument("--tool", default="C167BootTool/ME7BootTool.py")
    p.set_defaults(fn=cmd_boot)

    p = sub.add_parser("sgo")
    p.add_argument("aktion", choices=["info", "entpacken", "bauen"])
    p.add_argument("datei", nargs="?")
    p.add_argument("aus", nargs="?")
    p.add_argument("aus2", nargs="?")
    p.add_argument("--profil", choices=list(profiles.PROFILES))
    p.add_argument("--patch", action="append")
    p.set_defaults(fn=cmd_sgo)

    p = sub.add_parser("umgebung")
    p.set_defaults(fn=cmd_umgebung)

    p = sub.add_parser("selbsttest")
    p.add_argument("--dateien")
    p.set_defaults(fn=cmd_selbsttest)
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if a.cmd == "sgo" and a.aktion == "bauen":
        a.vorlage, a.image, a.aus = a.datei, a.aus, a.aus2
    try:
        return a.fn(a) or 0
    except (WerkstattError, flash.FlashAbort, ValueError, KeyError) as e:
        fail(str(e))
        return 1
    except KeyboardInterrupt:
        say("\n  Abgebrochen.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
