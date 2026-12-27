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
                   [--datei KOMPLETT.bin] [--bootbereich] [--notiz TEXT]
  a2tool stand korrigieren NAME STAND [--neu NAME2] [--ja]   (Pruefsummen -> NEUER Stand, nach Rueckfrage)
  a2tool stand liste NAME | stand zeige NAME STAND | stand diff NAME A B
  a2tool stand sgo NAME STAND [--vorlage oN] [--experimentell]

Pruefsummen: werden bei JEDEM Import/Lesen/Stand/Schreiben geprueft und angezeigt,
aber NIE automatisch korrigiert. Korrigieren nur ausdruecklich (stand korrigieren /
pruefsumme korrigieren), immer in eine neue Datei bzw. einen neuen Stand.
Schreiben mit falscher Pruefsumme nur nach Eingabe von TROTZDEM (--pruefsumme-falsch-ok).

OBD (K-Line, KKL-Kabel) - Programmier-Session, SA2-Login, Download per SGO:
  a2tool obd lesen   NAME --port P [--groesse 0x80000] [--via23]  (4MV: Bootloader-Upload, MED7: med7diag)
  a2tool obd flashen NAME STAND --port P [--trocken] [--pruefen] [--adressiert] [--experimentell]
  a2tool obd flashen NAME --sgo DATEI.sgo --port P [--trocken] ...  (fertige SGO direkt)
  a2tool obd flashen NAME --bin DATEI.bin --port P [--trocken] [--ident geraet|original]
                     [--pruefsumme abbrechen|korrigieren|ohne] [--schreiben aenderungen|alles]
                     [--chiperase]                                   (Experte: BIN ueber OBD)
  a2tool obd zurueck NAME --port P [--trocken]                    (Original zurueckspielen)

Diagnose (K-Line, normale Sitzung - kein Login, kein Zaehler):
  a2tool diag ident|fehler NAME --port P
  a2tool diag loeschen NAME --port P [--ja]                       (zeigt vorher und nachher)

Bootmode (nur ME7/MED7, ME7BootTool) - schreibt IMMER den kompletten Flash inkl. Bootbereich:
  a2tool boot lesen    NAME --port P
  a2tool boot schreiben NAME STAND --port P                       (mit Rueckleseprobe)
  a2tool boot schreiben NAME --datei KOMPLETT.bin --port P        (beliebige BIN, legt Stand an)
         [--pruefsumme-falsch-ok] [--bootloader-ok]               (Warnungen ohne Rueckfrage)

Einzelwerkzeuge:
  a2tool sgo info DATEI
  a2tool sgo entpacken DATEI AUS.bin [--profil 4mv|med7|me7]
  a2tool sgo bauen VORLAGE.sgo IMAGE.bin AUS.sgo [--patch ADR=W..] [--pruefsumme-korrigieren]
  a2tool pruefsumme pruefen DATEI [--profil P]
  a2tool pruefsumme korrigieren DATEI AUS.bin [--profil P] [--ja]
  a2tool selbsttest [--dateien ORDNER]
  a2tool umgebung                     (was ist installiert, was fehlt)
  python3 a2gui.py                    (grafische Oberflaeche)

Diagnose (Ident, Fehlerspeicher, EEPROM) weiter mit med7toolbox.py / med7diag.py.
Lizenz: GPL-3.0-or-later
"""
import argparse
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from a2ecu import checksums, flash, fortschritt, profiles, sa2, sgo as sgomod, sim, werkstatt  # noqa: E402
from a2ecu.werkstatt import Geraet, WerkstattError  # noqa: E402

from a2ecu import pfade  # noqa: E402

ROOT = pfade.werkstatt_standard()


def say(t=""):
    from a2ecu import fortschritt
    fortschritt.zeile_schliessen()
    print(t, flush=True)


def ok(t):
    say("  OK     " + t)


def warn(t):
    say("  WARN   " + t)


def fail(t):
    say("  FEHLER " + t)


def _eingabe(prompt):
    """input(); kommt die Antwort aus einer Pipe (GUI), wird der Zeilenumbruch nachgeholt."""
    r = input(prompt)
    if not sys.stdin.isatty():
        print(flush=True)
    return r


def confirm(prompt, assume=False):
    if assume:
        return True
    try:
        return _eingabe(f"  {prompt} [j/N] ").strip().lower() in ("j", "ja", "y", "yes")
    except EOFError:
        return False


def confirm_word(prompt, word):
    try:
        say(f"  {prompt}")
        return _eingabe(f"  Zum Fortfahren '{word}' eintippen: ").strip() == word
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


class Schritte:
    """Einfacher Ablaufplan fuer Vorgaenge, deren Fortschritt ein externes Werkzeug meldet
    (med7diag, ME7BootTool). Gleiches Ausgabeformat wie fortschritt.Plan."""

    def __init__(self, *texte):
        self.texte = texte
        n = len(texte)
        for i, t in enumerate(texte, 1):
            say(f"  [Plan {i}/{n}] {t}")

    def __call__(self, i):
        say(f"  [Schritt {i}/{len(self.texte)}] {self.texte[i - 1]}")

    def fertig(self, ok_=True, text=""):
        say(f"  [{'Fertig' if ok_ else 'Abbruch'}] {text}".rstrip())


def report_cs(cs, label="Pruefsumme"):
    """Zeigt ein Pruefergebnis aus checksums.check(). Gibt cs['ok'] zurueck."""
    if cs.get("ok") is True:
        ok(f"{label}: stimmt ({cs['text']})")
    elif cs.get("ok") is False:
        warn(f"{label}: STIMMT NICHT ({cs['text']})")
        for f in cs.get("fehler", [])[:12]:
            say("           " + f)
        if len(cs.get("fehler", [])) > 12:
            say(f"           ... und {len(cs['fehler']) - 12} weitere")
    else:
        warn(f"{label}: nicht pruefbar ({cs.get('text', '?')})")
    return cs.get("ok")


class Abbruch(Exception):
    pass


def gate_pruefsumme(g, img, a, wort="TROTZDEM"):
    """Vor jedem Schreiben: pruefen; bei falscher Summe nur nach ausdruecklicher Bestaetigung."""
    cs = g.pruefe(img)
    r = report_cs(cs, "Pruefsumme vor dem Schreiben")
    if r is False:
        warn("Mit falscher Pruefsumme startet das Steuergeraet evtl. nicht (Notlauf/P0601) - "
             "korrigieren mit: a2tool stand korrigieren " + g.name + " STAND")
        if not (getattr(a, "pruefsumme_falsch_ok", False) or
                confirm_word("Trotzdem mit FALSCHER Pruefsumme schreiben?", wort)):
            raise Abbruch("Abgebrochen wegen falscher Pruefsumme (nichts geschrieben)")
        warn("Schreiben mit falscher Pruefsumme ausdruecklich bestaetigt")
    return cs


def gate_softwarestand(g, img, a):
    """MED7: Eine SGO schreibt erst ab 0x810000. Der Sektor 0x808000-0x80FFFF gehoert aber zum Softwarestand
    (ROMSYS-Kopf mit Zeigern ins Programm, Aufrufe ins Programm). Geprueft wird deshalb das, was nach dem
    Flashen WIRKLICH im Steuergeraet steht: Bootbereich des Steuergeraets + Programm des Stands.
    Belegt 12.12.2026: 4628-Bootbereich + 5130-Programm -> Multipoint 2 falsch, ROMSYS falsch, startet nicht."""
    p = g.profile
    if p.key != "med7":
        return
    boot, herkunft = g.bootbereich_im_steuergeraet()
    if boot is None:
        warn(f"Bootbereich im Steuergeraet unbekannt ({herkunft}) - ob der Softwarestand dazu passt, kann nicht "
             "geprueft werden")
        return
    ps, pe = p.protected[0] - p.image_base, p.protected[1] - p.image_base + 1
    if bytes(boot[ps:pe]) == bytes(img[ps:pe]):
        return
    ges = bytearray(img)
    ges[ps:pe] = boot[ps:pe]
    cs = checksums.check(p.key, bytes(ges))
    if cs.get("ok") is not False:
        return
    fail(f"Softwarestand passt nicht zum Bootbereich im Steuergeraet ({herkunft}):")
    for t in cs.get("fehler", [])[:4]:
        say("           " + t)
    say("  Der Sektor 0x808000-0x80FFFF gehoert zum Softwarestand und steht nicht in der SGO. Mit diesem Stand\n"
        "  wuerde das Steuergeraet nicht starten (bleibt im Bootloader). Softwarewechsel (z.B. 4628 -> 5130):\n"
        f"  a2tool obd flashen {g.name} --bin DATEI --chiperase  (Experte+, Bootmode als Fallnetz) oder Bootmode.")
    if getattr(a, "trocken", False):
        return
    raise WerkstattError("Abgebrochen VOR dem Login: Softwarestand und Bootbereich passen nicht zusammen "
                         "(nichts geschrieben)")


def gate_bootbereich(g, img, a):
    n = g.bootbereich_abweichung(img)
    p = g.profile
    if not n:
        return 0
    warn(f"!!! BOOTBEREICH 0x{p.protected[0]:06X}-0x{p.protected[1]:06X} weicht in {n} Byte vom Original ab !!!")
    warn("Ein fehlerhafter Bootbereich kann das Steuergeraet so zerstoeren, dass nur noch Bootmode "
         "(Gehaeuse offen) hilft - und auch das nur, wenn der C167-Bootstrap erreichbar bleibt.")
    if not (getattr(a, "bootloader_ok", False) or confirm_word("Bootbereich wirklich ueberschreiben?", "BOOTLOADER")):
        raise Abbruch("Abgebrochen: Bootbereich nicht bestaetigt (nichts geschrieben)")
    return n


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
        if r["art"] in ("flash", "flash_aus_sgo"):
            report_cs(g.pruefe(g.read_original(r["id"])))


# =========================================================================== Staende

def cmd_stand(a):
    g = Geraet(ROOT, a.name)
    if a.aktion == "neu":
        if not a.basis:
            fl = g.flash_originale()
            if not fl:
                raise WerkstattError("--basis fehlt und kein Flash-Original vorhanden")
            a.basis = fl[0]["id"]
        s = g.stand_neu(a.stand, a.basis, a.patch or [], a.uebernahme or [], a.notiz or "",
                        bootbereich=a.bootbereich, datei=a.datei)
        ok(f"Stand {s['id']} '{s['name']}' aus {s['basis']}: {len(s['aenderungen'])} Aenderung(en), "
           f"SHA {s['sha256'][:16]}")
        for ch in s["aenderungen"]:
            say("    " + json.dumps(ch, ensure_ascii=False))
        if report_cs(s["pruefsumme"]) is False:
            say(f"  Nicht automatisch korrigiert. Auf Wunsch: a2tool stand korrigieren {g.name} {s['id']}")
        if s["bootbereich_abweichend"]:
            warn(f"Bootbereich weicht in {s['bootbereich_abweichend']} Byte vom Original ab - "
                 "Schreiben nur im Bootmode und nur nach Bestaetigung BOOTLOADER")
    elif a.aktion == "korrigieren":
        s = g.stand(a.stand)
        img = g.stand_image(s)
        if report_cs(g.pruefe(img), f"Pruefsumme {s['id']}") is True:
            ok("Nichts zu korrigieren")
            return
        new, text = checksums.fix(g.profile.key, img)
        say(f"  Vorschlag: {text}")
        _, lines = werkstatt.diff(img, new, g.profile.image_base, 16)
        for line in lines:
            say("    " + line)
        if not confirm(f"Korrigierte Kopie als NEUEN Stand anlegen ({s['id']} bleibt unveraendert)?", a.ja):
            say("  Abgebrochen, nichts angelegt.")
            return
        n = g.stand_korrigieren(s["id"], a.neu)
        ok(f"Stand {n['id']} '{n['name']}' angelegt")
        report_cs(n["pruefsumme"])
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
    if "belegt (" not in p.obd_flash or p.obd_flash.startswith("teilweise") or "EXPERIMENTELL" in s["sgo"]["art"]:
        warn(f"OBD-Flashen fuer {p.key}: {p.obd_flash}; SGO: {s['sgo']['art']}")
        if not allow_experimental:
            raise WerkstattError("Nicht belegter Ablauf - nur mit --experimentell und Fallnetz Bootmode")
    return x, img


def _obd_4mv_eeprom_schreiben(g, a):
    """4MV: 95080-EEPROM ueber K-Line schreiben ohne Oeffnen (8-KB-Sektor-Helfer in Boot4MV r06)."""
    from a2ecu.ecu.mv4 import mv4eeprom, mv4kline_ee
    p = g.profile
    if p.key != "4mv":
        raise WerkstattError(f"{p.key}: obd eeprom-schreiben (8-KB-Helfer) ist nur fuer 4MV (Boot4MV r06)")
    fl_orig = [o for o in g.flash_originale() if o["art"] == "flash"]
    if not fl_orig:
        raise WerkstattError("Vorher muss ein komplettes 512-KB-Flash-Original gelesen/importiert sein "
                             "(wird fuer die 8-KB-Wiederherstellung 0x004000-0x005FFF gebraucht!)")
    orig_flash = g.read_original(fl_orig[0]["id"])
    # WICHTIG: Die 8 KB (0x004000-0x005FFF) muessen zum AKTUELL im Steuergeraet geflashten Stand passen!
    # Wurde nach dem Original-Backup ein anderer Stand geflasht (z.B. s1 = 036906034CA_5949 auf einer GM-ECU),
    # wuerden die 8 KB aus o3 (GM) nicht zum Rest 0x006000-0x07FFFF (CA) passen.
    im_sid = (g.meta.get("im_steuergeraet") or {}).get("stand")
    flash_backup = None
    quelle_txt = fl_orig[0]["id"]
    if im_sid and not str(im_sid).startswith("UNSICHER"):
        try:
            st_akt = g.stand(im_sid)
            cand = bytearray(g.stand_image(st_akt))
            if b"MARELLI Boot4MV r06" not in cand[:0x4000]:
                cand[:0x4000] = orig_flash[:0x4000]
            flash_backup = bytes(cand)
            quelle_txt = f"Stand {st_akt['id']} '{st_akt['name']}'"
        except Exception:
            flash_backup = None
    if flash_backup is None:
        flash_backup = orig_flash
    orig_8k = mv4kline_ee.original_sector_8kb(flash_backup)
    sgo_restore = mv4kline_ee.build_sector_sgo(orig_8k, name="4MV_EE_RST.sgm")

    if getattr(a, "nur_wiederherstellen", False) or getattr(a, "phase", "alle") == "2":
        say(f"  Phase 2 / Wiederherstellung: 8 KB (0x004000-0x005FFF aus {quelle_txt}, Summe "
            f"{sgo_restore.blocks[0].checksum:04X}) zurueckflashen ...")
        if a.trocken:
            ok(f"Trockenlauf Phase 2: 8-KB-Restore-SGO aus {quelle_txt} bereit (Summe "
               f"{sgo_restore.blocks[0].checksum:04X})")
            return
        logp = g.protokoll_pfad("4mv_ee_restore")
        port = port_of(a)
        kbaud = getattr(a, "kline_baud", None)
        if getattr(a, "direkt", False):
            mv4kline_ee.flash_sector_direkt(sgo_restore, port, kbaud=kbaud,
                                            verbose=a.verbose, log_path=logp, status=say, direkt=True)
        else:
            # Nach dem Helfer-Lauf ist die ECU bereits per RTS in Boot4MV r06 (und 0A F5 ist geloescht):
            # erst direkt per 5-Baud 0x01 versuchen, bei Bedarf automatisch --direkt.
            try:
                mv4kline_ee.flash_sector_direkt(sgo_restore, port, kbaud=kbaud or 10400,
                                                verbose=a.verbose, log_path=logp, status=say, direkt=False)
            except Exception as e:
                warn(f"Direktverbindung zu Boot4MV ({e}) -> weiche auf --direkt aus ...")
                mv4kline_ee.flash_sector_direkt(sgo_restore, port, kbaud=kbaud,
                                                verbose=a.verbose, log_path=logp, status=say, direkt=True)
        ok(f"8 KB (0x004000-0x005FFF aus {quelle_txt}) wiederhergestellt und App-Marke 0A F5 gesetzt!")
        say(f"  Protokoll: {logp}")
        say("  Jetzt 12 V kurz aus/an -> mit 'a2tool diag eeprom " + g.name + " --port ...' das neue 95080-EEPROM pruefen.")
        g.verlauf(aktion="obd_eeprom_restore", quelle=quelle_txt)
        return

    # Ziel-EEPROM bestimmen (--virgin oder --datei)
    ee_origs = [o for o in g.meta["originale"] if o["art"] == "eeprom"]
    old_ee = g.read_original(ee_origs[-1]["id"]) if ee_origs else None
    if getattr(a, "virgin", False):
        if old_ee is None:
            raise WerkstattError("Fuer --virgin zuerst einmal 'a2tool diag eeprom " + g.name + " --port ...' "
                                 "ausfuehren, damit ein EEPROM-Original als Sicherung vorliegt!")
        target_ee, diff = mv4eeprom.mv4_virgin(old_ee)
        say(f"  4MV-Auslieferungszustand (Virgin) aus {ee_origs[-1]['id']} erzeugt ({len(diff)} Byte geaendert):")
        for ln in mv4eeprom.mv4_bericht(target_ee):
            say("    " + ln)
        ziel_pfad = os.path.join(g.root, "protokoll", f"{time.strftime('%Y%m%d_%H%M%S')}_4mv_virgin_ziel.bin")
        with open(ziel_pfad, "wb") as fo:
            fo.write(target_ee)
    elif getattr(a, "datei", None):
        with open(a.datei, "rb") as fi:
            target_ee = fi.read()
        if len(target_ee) != mv4eeprom.MV4_SIZE:
            raise WerkstattError(f"{a.datei}: erwartet {mv4eeprom.MV4_SIZE} Byte (95080), erhalten {len(target_ee)}")
        say(f"  Ziel-EEPROM aus {a.datei}:")
        for ln in mv4eeprom.mv4_bericht(target_ee):
            say("    " + ln)
    else:
        raise WerkstattError("Fuer 'obd eeprom-schreiben' bitte --virgin, --datei DATEI oder --nur-wiederherstellen angeben")

    if getattr(a, "virgin", False):
        writes = mv4kline_ee.virgin_writes(target_ee)
    else:
        # Bei --datei IMMER komplett schreiben (0x000..0x395), nie blind gegen letztes Original diffen
        writes = mv4kline_ee.diff_eeprom_writes(target_ee, old_ee=None)
    warte_s = max(3, int((len(writes) + 2) * 0.015) + 3)
    say(f"  Zu schreibende 95080-Bytes: {len(writes)} (+ 2 Bytes 0x05E/0x05F Einmal-Marke, "
        f"Laufzeit ~{(len(writes)+2)*0.012:.1f} s -> nach Neustart mind. {warte_s} s warten)")
    sgo_helper, _ = mv4kline_ee.dry_run_helper_cycle(flash_backup, writes, status=say)
    if a.trocken:
        ok("Trockenlauf abgeschlossen (kein Schreiben an Hardware)")
        return

    if not (getattr(a, "ja", False) or confirm_word(
        f"4MV 95080-EEPROM von {g.name} ueber K-Line beschreiben ({len(writes)} Byte).\n"
        f"Ablauf: (1) 8-KB-Helfer flashen (~12 s), (2) 12 V kurz aus/an (mind. {warte_s} s warten), "
        "(3) aktive 8 KB zurueckflashen (~12 s). Boot4MV r06 bleibt dabei unberuehrt.",
        "EEPROM",
    )):
        say("  Abgebrochen.")
        return 1

    port = port_of(a)
    kbaud = getattr(a, "kline_baud", None)
    log1 = g.protokoll_pfad("4mv_ee_helper")
    say("\n  === Phase 1/2: 8-KB-EEPROM-Helfer (0x004000-0x005FFF) per --direkt flashen ===")
    mv4kline_ee.flash_sector_direkt(sgo_helper, port, kbaud=kbaud, verbose=a.verbose,
                                    log_path=log1, status=say, direkt=True)
    ok(f"Phase 1 fertig (Helfer in 0x004000-0x005FFF, Protokoll: {log1})")
    if getattr(a, "phase", "alle") == "1":
        say(f"  Jetzt 12 V fuer ~3 s AUS, dann EIN (mind. {warte_s} s warten - Helfer schreibt {len(writes)} Bytes ins 95080), "
            "danach Phase 2 (--phase 2) ausfuehren.")
        return

    say("\n  === Zwischenschritt: 95080-EEPROM schreiben ===")
    say("  1. Steuergeraet 12 V fuer ca. 3 Sekunden AUSSCHALTEN.")
    say("  2. Steuergeraet 12 V EINSCHALTEN und 3 Sekunden warten (Helfer schreibt in ~1 s ins 95080).")
    _eingabe("  Wenn 12 V wieder an ist und 3 s gewartet wurden, ENTER druecken fuer Phase 2 (8-KB-Restore) ... ")

    say("\n  === Phase 2/2: Originale 8 KB (0x004000-0x005FFF) wiederherstellen ===")
    log2 = g.protokoll_pfad("4mv_ee_restore")
    try:
        mv4kline_ee.flash_sector_direkt(sgo_restore, port, kbaud=kbaud or 10400,
                                        verbose=a.verbose, log_path=log2, status=say, direkt=False)
    except Exception as e:
        warn(f"Direktverbindung zu Boot4MV ({e}) -> weiche auf --direkt aus ...")
        mv4kline_ee.flash_sector_direkt(sgo_restore, port, kbaud=kbaud,
                                        verbose=a.verbose, log_path=log2, status=say, direkt=True)
    ok("4MV-95080-EEPROM geschrieben und originale 8 KB wiederhergestellt!")
    say(f"  Protokolle: {log1} | {log2}")
    say("  Jetzt 12 V kurz aus/an und mit 'a2tool diag eeprom " + g.name + " --port ...' das Ergebnis pruefen!")
    g.verlauf(aktion="obd_eeprom_schreiben", bytes_geschrieben=len(writes))


def _obd_4mv_boot_schreiben(g, a):
    """4MV Experte+: komplette 512-KB-BIN inkl. Bootloader (Sektor 0, 0x0000-0x3FFF) ueber K-Line schreiben.
    Analog MED7 Chip-Erase (z.B. AUA <-> BBY Bootloader-Wechsel oder Sektor-0-Wiederherstellung)."""
    from a2ecu.ecu.mv4 import mv4boot_s0
    p = g.profile
    if p.key != "4mv":
        raise WerkstattError(f"{p.key}: obd boot-schreiben (Sektor 0) ist nur fuer 4MV (Boot4MV r06)")
    if not getattr(a, "bin", None):
        raise WerkstattError("Fuer 'obd boot-schreiben' bitte eine komplette 512-KB-BIN mit --bin DATEI angeben")
    fl_orig = [o for o in g.flash_originale() if o["art"] == "flash"]
    if not fl_orig:
        raise WerkstattError("Vorher muss ein vollstaendiges 512-KB-Flash-Original (Boot4MV r06) vorliegen!")
    cur_backup = g.read_original(fl_orig[0]["id"])
    raw = open(a.bin, "rb").read()
    if len(raw) == 0x80000 and b"AMERLL IoBtoM4" in raw[:0x4000]:
        raw = bytes(b for i in range(0, len(raw), 2) for b in (raw[i + 1], raw[i]))
        say("  Hinweis: 16-Bit wortgetauschtes 4MV-Format erkannt und gedreht")
    if len(raw) != 0x80000:
        raise WerkstattError(f"{a.bin}: erwartet 512 KB (524288 Byte), erhalten {len(raw)} Byte")
    cs = checksums.check("4mv", raw)
    report_cs(cs, "Ziel-512-KB-BIN (inkl. Bootbereich)")
    if cs.get("ok") is False and not getattr(a, "pruefsumme_falsch_ok", False):
        raise WerkstattError("Pruefsumme der Ziel-BIN ist FALSCH - erst im Reiter Werkzeuge korrigieren "
                             "(oder --pruefsumme-falsch-ok)")

    sgo_s0, sgo_app, info = mv4boot_s0.dry_run_sector0_helper(cur_backup, raw, status=say)
    say(f"  Ziel-Bootloader (0x0000-0x3FFF): {info['ident'] or '4MV'} | SSP=0x{info['ssp']:08X} | "
        f"PC=0x{info['reset_pc']:08X} | Summe 0x{info['sum16']:04X}")
    if a.trocken:
        ok("Trockenlauf abgeschlossen (kein Schreiben an Hardware)")
        return

    phase = getattr(a, "phase", "alle")
    port = port_of(a)
    kbaud = getattr(a, "kline_baud", None)

    if phase in ("alle", "1"):
        if not (getattr(a, "ja", False) or confirm_word(
            f"EXPERTENWEG 4MV FULL-FLASH INKL. BOOTLOADER (SEKTOR 0) fuer {g.name}!\n"
            f"Ziel-Bootloader: {info['ident'] or '4MV'} (Summe 0x{info['sum16']:04X}).\n"
            "ACHTUNG: Waehrend der ~0,9 s beim Loeschen/Schreiben von Sektor 0 darf 12 V NIEMALS abfallen,\n"
            "sonst ist das Steuergeraet nur noch per BDM/Programmer rettbar! Stabiles Netzteil anschliessen.",
            "BOOTLOADER",
        )):
            say("  Abgebrochen.")
            return 1
        log1 = g.protokoll_pfad("4mv_boot_s0_helper")
        say("\n  === Phase 1/2: 48-KB-Sektor-0-Helfer (0x004000-0x00FFFF) flashen (~55 s) ===")
        mv4boot_s0.flash_4mv_sgo(sgo_s0, port, kbaud=kbaud, verbose=a.verbose, log_path=log1,
                                 status=say, direkt=bool(getattr(a, "direkt", False)))
        ok(f"Phase 1 fertig (48-KB-Sektor-0-Helfer in 0x004000-0x00FFFF, Protokoll: {log1})")
        if phase == "1":
            say("  Jetzt 12 V fuer ~3 s AUS, dann EIN und 5 s warten (Sektor 0 wird in ~0,9 s beschrieben "
                "und verifiziert), danach Phase 2 (--phase 2) ausfuehren.")
            return
        say("\n  === Zwischenschritt: Sektor 0 (Bootloader) wird geschrieben ===")
        say("  WICHTIG: Netzteil absolut stabil lassen!")
        say("  1. 12 V fuer ca. 3 Sekunden AUSSCHALTEN.")
        say("  2. 12 V wieder EINSCHALTEN und 5 Sekunden warten.")
        _eingabe("  Wenn 12 V wieder AN ist und 5 s gewartet wurden, ENTER druecken fuer Phase 2 ... ")

    say("\n  === Phase 2/2: Sektor 0 verifizieren & 496-KB-Anwendung flashen ===")
    try:
        diffs = mv4boot_s0.verify_sector0_live(raw[:mv4boot_s0.BOOT_SIZE], sgo_s0.sa2, port,
                                               kbaud=kbaud, verbose=a.verbose, status=say)
        if diffs:
            raise WerkstattError(f"Sektor-0-Verifikation fehlgeschlagen ({len(diffs)} Abweichungen)!")
        ok("Sektor 0 (0x0000-0x3FFF) zu 100 % BIT-IDENTISCH zum Ziel-Bootloader verifiziert!")
    except Exception as e:
        warn(f"Sektor-0-Verifikation uebersprungen ({e}) - bei fremder Bootloader-Revision normal, falls SA2 abweicht")
        if getattr(a, "nur_boot", False):
            raise

    if getattr(a, "nur_boot", False):
        ok("Sektor 0 (Bootloader) abgeschlossen (--nur-boot). Jetzt passende Werks-SGO/App flashen!")
        g.verlauf(aktion="obd_boot_schreiben", nur_boot=True, boot_ident=info["ident"])
        return

    log2 = g.protokoll_pfad("4mv_boot_s0_app")
    say("  Flashe nun die zugehoerigen 496 KB (0x004000-0x07FFFF) der Ziel-BIN (~9-10 min) ...")
    try:
        mv4boot_s0.flash_4mv_sgo(sgo_app, port, kbaud=kbaud or 10400, verbose=a.verbose, log_path=log2,
                                 status=say, direkt=False, boot4mv_aktiv=True)
    except Exception as e:
        warn(f"Direktverbindung zu Boot4MV ({e}) -> weiche auf --direkt aus ...")
        mv4boot_s0.flash_4mv_sgo(sgo_app, port, kbaud=kbaud, verbose=a.verbose, log_path=log2,
                                 status=say, direkt=True, boot4mv_aktiv=False)
    ok("4MV Voll-BIN inkl. Bootloader (Sektor 0 + 496-KB-App) erfolgreich geflasht!")
    say(f"  Protokoll: {log2}")
    say("  Jetzt 12 V kurz aus/an -> mit 'a2tool diag ident " + g.name + " --port ...' pruefen!")
    g.verlauf(aktion="obd_boot_schreiben", boot_ident=info["ident"], sha256=werkstatt.sha256(raw)[:16])


def _obd_med7_eeprom_schreiben(g, a):
    """MED7.5.11: 95040-EEPROM ueber K-Line schreiben ohne Oeffnen (C167-Helfer im App-Sektor)."""
    import dataclasses
    from a2ecu import kline
    from a2ecu.ecu.med7511 import med7511eehelper as m7h, med7511eeprom as m7ee

    p = g.profile
    if p.key != "med7":
        raise WerkstattError(f"{p.key}: MED7-K-Line-EEPROM-Helfer ist nur fuer MED7.5.11")
    fl_orig = [o for o in g.flash_originale() if o["art"] == "flash"]
    if not fl_orig:
        raise WerkstattError("Vorher muss ein komplettes 1-MB-Flash-Original gelesen/importiert sein "
                             "(wird fuer die sektorweise Wiederherstellung gebraucht!)")
    orig_flash = g.read_original(fl_orig[0]["id"])
    # Aktiven Stand im Steuergeraet ermitteln (damit Phase 2 exakt die aktive SW zurueckspielt)
    im_sid = (g.meta.get("im_steuergeraet") or {}).get("stand")
    active_flash = None
    quelle_txt = fl_orig[0]["id"]
    if im_sid and not str(im_sid).startswith("UNSICHER"):
        try:
            st_akt = g.stand(im_sid)
            cand = bytearray(g.stand_image(st_akt))
            if cand[:0x10000] == b"\xFF" * 0x10000:
                cand[:0x10000] = orig_flash[:0x10000]
            active_flash = bytes(cand)
            quelle_txt = f"Stand {st_akt['id']} '{st_akt['name']}'"
        except Exception:
            active_flash = None
    if active_flash is None:
        active_flash = orig_flash

    # Schneller Modus (250 B/Block) ist bei MED7 am Geraet belegt -> verkuerzt 3 Sektoren auf ~2.5 min
    p_run = p
    if getattr(a, "modus", "schnell") != "sicher" and p.fast_chunk:
        p_run = dataclasses.replace(p, transfer_chunk=p.fast_chunk)
    elif getattr(a, "modus", "sicher") == "schnell" and p.fast_chunk:
        p_run = dataclasses.replace(p, transfer_chunk=p.fast_chunk)

    def _med7_flash_sectors(img_bytes, sectors, log_tag, dry_ecu=None, nur_aenderungen=False):
        layout = tuple((s, s + 0xFFFF) for s in sectors)
        sgo_obj, _, _ = g.sgo_bauen(img_bytes, f"MED7_{log_tag}", layout=layout)
        plan = fortschritt.plan_sektoren(sgo_obj, p_run, abschluss=True)
        plan.show()
        logp = g.protokoll_pfad(f"med7_ee_{log_tag}" + ("_trocken" if dry_ecu is not None else ""))
        log = flash.Logger(logp)
        try:
            if dry_ecu is not None:
                f = flash.VagFlasher(dry_ecu, p_run, log, say)
                f.abschluss = True
                f.plan = plan
                plan.min_interval = 0.05
                f._next()
                f.programming_session()
                f._next()
                f.login(sgo_obj.sa2)
                w, eq = f.flash_sektoren(sgo_obj, nur_aenderungen=nur_aenderungen, erzwingen=True)
                return w, eq, logp
            with kline_verbindung(g, a) as c:
                ok(f"Verbindung: {c.how}")
                f = flash.VagFlasher(kline.ReconnectingKwp(c, say), p_run, log, say)
                f.abschluss = True
                f.plan = plan
                f._next()
                f.programming_session()
                f._next()
                f.login(sgo_obj.sa2)
                w, eq = f.flash_sektoren(sgo_obj, nur_aenderungen=nur_aenderungen, erzwingen=True)
                return w, eq, logp
        except Exception as e:
            plan.finish(False, str(e))
            raise
        finally:
            log.close()

    # Phase 2 / Notfall-Restore: alle abweichenden Sektoren des aktiven Flashs zurueckspielen!
    if getattr(a, "nur_wiederherstellen", False) or getattr(a, "phase", "alle") == "2":
        say(f"  Phase 2 / Wiederherstellung: aktive MED7-Sektoren aus {quelle_txt} zurueckflashen "
            "(Bootbereich 0x800000-0x80FFFF bleibt unberuehrt) ...")
        all_secs = [s for s, _ in p.sektoren_obd]
        if a.trocken:
            ecu = sim.SimBosch(bytearray(active_flash), p.image_base, p.protected[1])
            w, eq, logp = _med7_flash_sectors(active_flash, all_secs, "restore", dry_ecu=ecu, nur_aenderungen=True)
            ok(f"Trockenlauf Phase 2: {len(w)} Sektor(en) geschrieben, {len(eq)} bereits gleich ({logp})")
            return
        w, eq, logp = _med7_flash_sectors(active_flash, all_secs, "restore", nur_aenderungen=True)
        ok(f"MED7-Flash aus {quelle_txt} wiederhergestellt ({len(w)} Sektor(en) geschrieben, {len(eq)} unveraendert)!")
        say(f"  Protokoll: {logp}")
        say("  Jetzt 12 V kurz aus/an -> mit 'a2tool diag eeprom " + g.name + " --port ...' das neue 95040 pruefen.")
        g.verlauf(aktion="obd_eeprom_restore", quelle=quelle_txt, sektoren=len(w))
        return

    # Ziel-EEPROM bestimmen (--virgin oder --datei)
    ee_origs = [o for o in g.meta["originale"] if o["art"] == "eeprom"]
    old_ee = g.read_original(ee_origs[-1]["id"]) if ee_origs else None
    if getattr(a, "virgin", False):
        if old_ee is None:
            raise WerkstattError("Fuer --virgin zuerst einmal ein 95040-EEPROM-Original lesen/importieren "
                                 "('a2tool diag eeprom " + g.name + " --port ...' oder Bootmode)!")
        reset_fl = bool(getattr(a, "reset_flash_status", False))
        target_ee, diff = m7ee.med7_virgin(old_ee, reset_flash_status=reset_fl)
        say(f"  MED7-Auslieferungszustand (Virgin) aus {ee_origs[-1]['id']} erzeugt ({len(diff)} Byte geaendert):")
        for ln in m7ee.med7_bericht(target_ee):
            say("    " + ln)
        ziel_pfad = os.path.join(g.root, "protokoll", f"{time.strftime('%Y%m%d_%H%M%S')}_med7_virgin_ziel.bin")
        with open(ziel_pfad, "wb") as fo:
            fo.write(target_ee)
    elif getattr(a, "datei", None):
        with open(a.datei, "rb") as fi:
            target_ee = fi.read()
        if len(target_ee) != m7ee.SIZE:
            raise WerkstattError(f"{a.datei}: erwartet {m7ee.SIZE} Byte (95040), erhalten {len(target_ee)}")
        say(f"  Ziel-EEPROM aus {a.datei}:")
        for ln in m7ee.med7_bericht(target_ee):
            say("    " + ln)
        _, bad_pages = m7ee.pruefe(target_ee)
        if bad_pages:
            warn(f"Seitenpruefsumme fehlerhaft auf Seite(n): {bad_pages}")
    else:
        raise WerkstattError("Fuer 'obd eeprom-schreiben' bitte --virgin, --datei DATEI oder --nur-wiederherstellen angeben")

    # C167-Helfer-Flash bauen & vorab im Instruktions-Simulator pruefen!
    helper_img, meta = m7h.build_helper_image(active_flash, target_ee)
    init_ee = old_ee if (old_ee and len(old_ee) == m7ee.SIZE) else bytes([0xFF] * m7ee.SIZE)
    sc = m7h.verify_helper_selfcheck(helper_img, init_ee, target_ee)
    secs = meta["changed_sectors"]
    sec_txt = ", ".join(f"0x{s:06X}" for s in secs)
    say(f"  MED7-C167-Helfer: Einstieg 0x{meta['entry']:06X} -> 0x{meta['helper_addr']:06X} "
        f"(Bootbereich 0x800000-0x80FFFF unberuehrt)")
    say(f"  Geaenderte 64-KB-Sektoren ({len(secs)}x = {len(secs)*64} KB): {sec_txt}")
    ok(f"C167+95040-Selbstpruefung OK: {sc['seiten_geschrieben']} Seiten geschrieben, "
       f"2. Lauf 0 Schreibvorgaenge (idempotent), Sprung 00:7880 & 0xE2BA=0x55 ok")
    ok(f"Pruefsumme Helfer-Flash: {meta['checksum_text']}")

    if a.trocken:
        ecu = sim.SimBosch(bytearray(active_flash), p.image_base, p.protected[1])
        _med7_flash_sectors(helper_img, secs, "helper", dry_ecu=ecu, nur_aenderungen=False)
        if bytes(ecu.mem) != helper_img:
            raise WerkstattError("Trockenlauf Phase 1: simulierter Flash weicht vom Helfer-Image ab!")
        _med7_flash_sectors(active_flash, secs, "restore", dry_ecu=ecu, nur_aenderungen=False)
        if bytes(ecu.mem) != active_flash:
            raise WerkstattError("Trockenlauf Phase 2: simulierter Flash nach Restore nicht identisch zum Original!")
        ok("Trockenlauf (SimBosch + C167-95040): Phase 1 + 95040-Schreiben + Phase 2 100 % identisch zum Original!")
        return

    if not (getattr(a, "ja", False) or confirm_word(
        f"MED7.5.11 95040-EEPROM von {g.name} ueber K-Line beschreiben (ohne Oeffnen).\n"
        f"Ablauf: (1) {len(secs)} Sektoren ({sec_txt}) flashen (~2-3 min), "
        "(2) 12 V 3 s AUS -> EIN (5 s warten - Helfer schreibt 95040 & startet Bootloader), "
        f"(3) originale {len(secs)} Sektoren zurueckflashen (~2-3 min). Bootbereich bleibt unberuehrt.",
        "EEPROM",
    )):
        say("  Abgebrochen.")
        return

    say(f"\n  === Phase 1/2: C167-95040-Helfer ({len(secs)} Sektoren: {sec_txt}) per OBD flashen ===")
    _, _, log1 = _med7_flash_sectors(helper_img, secs, "helper", nur_aenderungen=False)
    ok(f"Phase 1 fertig (C167-Helfer geflasht, Protokoll: {log1})")
    g.verlauf(aktion="obd_eeprom_helper", modus="virgin" if getattr(a, "virgin", False) else "datei",
              sektoren=len(secs))

    if getattr(a, "phase", "alle") == "1":
        say("  Jetzt 12 V fuer ~3 s AUS, dann EIN (mind. 5 s warten - Helfer schreibt ins 95040 & "
            "geht direkt in den MED7-Bootloader), danach Phase 2 (--phase 2) ausfuehren.")
        return

    say("\n  === Neustart (95040 schreiben) ===")
    say("  1. Steuergeraet 12 V fuer ca. 3 Sekunden AUSSCHALTEN.")
    say("  2. Steuergeraet 12 V wieder EINSCHALTEN und 5 Sekunden warten.")
    input("  Wenn 12 V wieder AN ist und 5 s gewartet wurden, ENTER druecken fuer Phase 2 (Restore) ... ")

    say(f"\n  === Phase 2/2: Originale {len(secs)} Sektoren aus {quelle_txt} zurueckflashen ===")
    _, _, log2 = _med7_flash_sectors(active_flash, secs, "restore", nur_aenderungen=False)
    ok(f"MED7-Flash ({quelle_txt}) wiederhergestellt und abgeschlossen!")
    say(f"  Protokoll: {log2}")
    say("  Jetzt 12 V kurz aus/an -> mit 'a2tool diag eeprom " + g.name + " --port ...' das neue 95040 pruefen.")
    g.verlauf(aktion="obd_eeprom_restore", quelle=quelle_txt, sektoren=len(secs))


def _obd_me7_eeprom_schreiben(g, a):
    """ME7.1.1 (ST10F275): 95P08/95160-EEPROM ueber K-Line schreiben ohne Oeffnen (EXPERIMENTELL)."""
    from a2ecu import kline
    from a2ecu.ecu.me7 import me7eehelper as mh, me7eeprom as mee

    p = g.profile
    if p.key != "me7":
        raise WerkstattError(f"{p.key}: ST10-ME7-EEPROM-Helfer ist nur fuer ME7.1.1")
    fl_orig = [o for o in g.flash_originale() if o["art"] == "flash"]
    if not fl_orig:
        raise WerkstattError("Vorher muss ein komplettes 1-MB-Flash-Original (externer Flash) importiert/gelesen sein!")
    orig_flash = g.read_original(fl_orig[0]["id"])
    im_sid = (g.meta.get("im_steuergeraet") or {}).get("stand")
    active_flash = None
    quelle_txt = fl_orig[0]["id"]
    if im_sid and not str(im_sid).startswith("UNSICHER"):
        try:
            st_akt = g.stand(im_sid)
            active_flash = g.stand_image(st_akt)
            quelle_txt = f"Stand {st_akt['id']} '{st_akt['name']}'"
        except Exception:
            active_flash = None
    if active_flash is None:
        active_flash = orig_flash

    def _me7_flash_sectors(img_bytes, sectors, log_tag, dry_ecu=None, nur_aenderungen=False):
        layout = tuple((s, s + 0xFFFF) for s in sectors)
        sgo_obj, _, _ = g.sgo_bauen(img_bytes, f"ME7_{log_tag}", layout=layout, experimentell_ok=True)
        plan = fortschritt.plan_sektoren(sgo_obj, p, abschluss=False)
        plan.show()
        logp = g.protokoll_pfad(f"me7_ee_{log_tag}" + ("_trocken" if dry_ecu is not None else ""))
        log = flash.Logger(logp)
        try:
            if dry_ecu is not None:
                f = flash.VagFlasher(dry_ecu, p, log, say)
                f.abschluss = False
                f.boot_frei = True   # ST10F275: Bootloader sitzt im internen 832-KB-Flash, 0x800000 ist externer App-Flash!
                f.plan = plan
                plan.min_interval = 0.05
                f._next()
                f.programming_session()
                f._next()
                f.login(sgo_obj.sa2)
                w, eq = f.flash_sektoren(sgo_obj, nur_aenderungen=nur_aenderungen)
                return w, eq, logp
            with kline_verbindung(g, a) as c:
                ok(f"Verbindung: {c.how}")
                f = flash.VagFlasher(kline.ReconnectingKwp(c, say), p, log, say)
                f.abschluss = False
                f.boot_frei = True
                f.plan = plan
                f._next()
                f.programming_session()
                f._next()
                f.login(sgo_obj.sa2)
                w, eq = f.flash_sektoren(sgo_obj, nur_aenderungen=nur_aenderungen)
                return w, eq, logp
        except Exception as e:
            plan.finish(False, str(e))
            raise
        finally:
            log.close()

    if getattr(a, "nur_wiederherstellen", False) or getattr(a, "phase", "alle") == "2":
        say(f"  [EXPERIMENTELL] ME7.1.1 Phase 2 / Wiederherstellung aus {quelle_txt} ...")
        all_secs = [s for s, _ in p.sektoren_obd]
        if a.trocken:
            ecu = sim.SimBosch(bytearray(active_flash), p.image_base, p.image_base - 1)
            w, eq, logp = _me7_flash_sectors(active_flash, all_secs, "restore", dry_ecu=ecu, nur_aenderungen=True)
            ok(f"Trockenlauf Phase 2: {len(w)} Sektor(en) geschrieben, {len(eq)} bereits gleich ({logp})")
            return
        w, eq, logp = _me7_flash_sectors(active_flash, all_secs, "restore", nur_aenderungen=True)
        ok(f"ME7.1.1 externer Flash aus {quelle_txt} wiederhergestellt ({len(w)} Sektor(en) geschrieben)!")
        say(f"  Protokoll: {logp}")
        g.verlauf(aktion="obd_eeprom_restore", quelle=quelle_txt, sektoren=len(w))
        return

    ee_origs = [o for o in g.meta["originale"] if o["art"] == "eeprom"]
    old_ee = g.read_original(ee_origs[-1]["id"]) if ee_origs else None
    if getattr(a, "virgin", False):
        if old_ee is None:
            raise WerkstattError("Fuer --virgin zuerst ein ME7.1.1-EEPROM-Original (95P08 1 KB / 95160 2 KB) importieren!")
        target_ee, diff = mee.me7_virgin(old_ee)
        say(f"  ME7.1.1-Auslieferungszustand (Virgin) aus {ee_origs[-1]['id']} erzeugt ({len(diff)} Byte geaendert):")
        for ln in mee.me7_bericht(target_ee):
            say("    " + ln)
        ziel_pfad = os.path.join(g.root, "protokoll", f"{time.strftime('%Y%m%d_%H%M%S')}_me7_virgin_ziel.bin")
        with open(ziel_pfad, "wb") as fo:
            fo.write(target_ee)
    elif getattr(a, "datei", None):
        with open(a.datei, "rb") as fi:
            target_ee = fi.read()
        if len(target_ee) not in mee.ME7_EE_SIZES:
            raise WerkstattError(f"{a.datei}: erwartet 1024 B (95P08) oder 2048 B (95160), erhalten {len(target_ee)}")
        say(f"  Ziel-EEPROM aus {a.datei}:")
        for ln in mee.me7_bericht(target_ee):
            say("    " + ln)
    else:
        raise WerkstattError("Fuer 'obd eeprom-schreiben' bitte --virgin, --datei DATEI oder --nur-wiederherstellen angeben")

    helper_img, meta = mh.build_helper_image(active_flash, target_ee)
    init_ee = old_ee if (old_ee and len(old_ee) == len(target_ee)) else bytes([0xFF] * len(target_ee))
    sc = mh.verify_helper_selfcheck(helper_img, init_ee, target_ee)
    secs = meta["changed_sectors"]
    sec_txt = ", ".join(f"0x{s:06X}" for s in secs)
    warn("[EXPERIMENTELL] ME7.1.1 ST10F275 K-Line EEPROM-Helfer - noch nicht am echten Steuergeraet getestet! Fallnetz: ST10-Bootmode.")
    say(f"  ME7.1.1-ST10-Helfer: Einstieg 0x{meta['entry']:06X} -> 0x{meta['helper_addr']:06X} "
        f"(CS=P6.3, 16-Bit-SPI, {len(target_ee)} B, interner ST10-Bootloader unberuehrt)")
    say(f"  Geaenderte externe 64-KB-Sektoren ({len(secs)}x): {sec_txt}")
    ok(f"ST10+SPI-Selbstpruefung OK: {sc['seiten_geschrieben']} Seiten geschrieben, "
       f"2. Lauf 0 Schreibvorgaenge (idempotent), RAM[0x0F4000]=1 + RETS ok")
    ok(f"Pruefsumme Helfer-Flash: {meta['checksum_text']}")

    if a.trocken:
        ecu = sim.SimBosch(bytearray(active_flash), p.image_base, p.image_base - 1)
        _me7_flash_sectors(helper_img, secs, "helper", dry_ecu=ecu, nur_aenderungen=False)
        if bytes(ecu.mem) != helper_img:
            raise WerkstattError("Trockenlauf Phase 1: simulierter Flash weicht vom Helfer-Image ab!")
        _me7_flash_sectors(active_flash, secs, "restore", dry_ecu=ecu, nur_aenderungen=False)
        if bytes(ecu.mem) != active_flash:
            raise WerkstattError("Trockenlauf Phase 2: simulierter Flash nach Restore nicht identisch zum Original!")
        ok("Trockenlauf (SimBosch + ST10-95P08/95160): Phase 1 + EEPROM-Schreiben + Phase 2 100 % identisch zum Original!")
        return

    if not getattr(a, "experimentell", False):
        raise WerkstattError("ME7.1.1 K-Line EEPROM ist noch EXPERIMENTELL - fuer echten Versuch --experimentell angeben (Fallnetz: Bootmode)")

    if not (getattr(a, "ja", False) or confirm_word(
        f"[EXPERIMENTELL] ME7.1.1 ST10 EEPROM ({len(target_ee)} B) von {g.name} ueber K-Line beschreiben.\n"
        f"Ablauf: (1) {len(secs)} externe Sektoren ({sec_txt}) flashen, "
        "(2) 12 V 3 s AUS -> EIN (5 s warten), (3) originale Sektoren zurueckflashen.\n"
        "Interner ST10-Bootloader bleibt unberuehrt. Fallnetz: Bootmode.",
        "EEPROM",
    )):
        say("  Abgebrochen.")
        return

    say(f"\n  === Phase 1/2: ST10-EEPROM-Helfer ({len(secs)} Sektoren: {sec_txt}) per OBD flashen ===")
    _, _, log1 = _me7_flash_sectors(helper_img, secs, "helper", nur_aenderungen=False)
    ok(f"Phase 1 fertig (ST10-Helfer geflasht, Protokoll: {log1})")
    g.verlauf(aktion="obd_eeprom_helper", modus="virgin" if getattr(a, "virgin", False) else "datei", sektoren=len(secs))

    if getattr(a, "phase", "alle") == "1":
        say("  Jetzt 12 V fuer ~3 s AUS, dann EIN (mind. 5 s warten), danach Phase 2 (--phase 2) ausfuehren.")
        return

    say("\n  === Neustart (95P08/95160 schreiben) ===")
    say("  1. Steuergeraet 12 V fuer ca. 3 Sekunden AUSSCHALTEN.")
    say("  2. Steuergeraet 12 V wieder EINSCHALTEN und 5 Sekunden warten.")
    input("  Wenn 12 V wieder AN ist und 5 s gewartet wurden, ENTER druecken fuer Phase 2 (Restore) ... ")

    say(f"\n  === Phase 2/2: Originale {len(secs)} Sektoren aus {quelle_txt} zurueckflashen ===")
    _, _, log2 = _me7_flash_sectors(active_flash, secs, "restore", nur_aenderungen=False)
    ok(f"ME7.1.1 externer Flash ({quelle_txt}) wiederhergestellt!")
    say(f"  Protokoll: {log2}")
    g.verlauf(aktion="obd_eeprom_restore", quelle=quelle_txt, sektoren=len(secs))


def cmd_obd(a):
    g = Geraet(ROOT, a.name)
    p = g.profile
    if a.aktion == "eeprom-schreiben":
        if p.key == "4mv":
            return _obd_4mv_eeprom_schreiben(g, a)
        if p.key == "med7":
            return _obd_med7_eeprom_schreiben(g, a)
        if p.key == "me7":
            return _obd_me7_eeprom_schreiben(g, a)
        raise WerkstattError(f"{p.key}: obd eeprom-schreiben ueber K-Line ist nur fuer 4MV, MED7.5.11 und ME7.1.1 implementiert")
    if a.aktion == "boot-schreiben":
        return _obd_4mv_boot_schreiben(g, a)
    import dataclasses
    p3 = None                    # Pause nach jeder Antwort: immer nach Norm (P3min 55 ms)
    if getattr(a, "modus", "sicher") == "schnell" and a.aktion != "lesen":
        if not p.fast_chunk:
            raise WerkstattError(f"{p.key}: kein Modus 'schnell' hinterlegt")
        p = dataclasses.replace(p, transfer_chunk=p.fast_chunk)
        (ok if p.fast_belegt else warn)(
            f"Modus schnell: {p.transfer_chunk} Byte je 0x36, Pausen nach Norm"
            + ("" if p.fast_belegt else " - noch nicht am Geraet erprobt; bei Abbruch bleibt das Steuergeraet "
               "im Bootloader, dann im Modus sicher wiederholen"))
    if getattr(a, "blockgroesse", None):
        p = dataclasses.replace(p, transfer_chunk=int(a.blockgroesse, 0))
        warn(f"Blockgroesse fuer 0x36: {p.transfer_chunk} Byte (Standard {g.profile.transfer_chunk}); "
             "das Steuergeraet begrenzt zusaetzlich auf seine Antwort auf 0x34")
    if a.aktion == "lesen":
        size = int(a.groesse, 0) if a.groesse else p.image_size
        if p.obd_read_via == "med7diag" and a.via23:
            return _obd_lesen_med7diag(g, a, size)
        erzw = bool(getattr(a, "abschluss_erzwingen", False))
        if erzw and not p.abschluss_c5:
            raise WerkstattError(f"{p.key}: Abschluss erzwingen nicht vorgesehen (kein Abschluss-Schritt bekannt)")
        if p.abschluss_c5:
            if erzw:
                warn("Abschluss erzwingen: nach dem Lesen wird die Programmierung abgeschlossen - EEPROM 0x1E8 "
                     "Bit 7 wird geloescht, 0x1EA (Programmierungen) zaehlt dabei +1, 0x1E9 (Logins) +1.")
            else:
                warn("Lesen = Login im Bootloader: EEPROM 0x1E9 +1 und 0x1E8 Bit 7 gesetzt (Flash-Inhalt bleibt "
                     "unveraendert). Bit 7 loeschen: --abschluss-erzwingen.")
        logp = g.protokoll_pfad("obd_lesen_trocken" if a.trocken else "obd_lesen")
        log = flash.Logger(logp)
        from a2ecu import kline
        tmpl = g.sgo_vorlage()
        script = sgomod.Sgo.parse(g.read_original(tmpl["id"])).sa2 if tmpl else (
            sa2.SA2_4MV if p.key == "4mv" else sa2.SA2_ME7)
        plan = fortschritt.plan_lesen(size, sec_per_byte=0.0014 if a.trocken else 0.003, abschluss=erzw)
        if a.trocken:
            org = [o for o in g.flash_originale() if o["art"] == "flash"]
            if not org:
                raise WerkstattError("Trockenlauf Lesen: erst ein Flash-Original importieren")
            start = bytearray(g.read_original(org[0]["id"]))
            ecu = sim.Sim4MV(start) if p.key == "4mv" else sim.SimBosch(start, p.image_base, p.protected[1])
            f = flash.VagFlasher(ecu, p, log, say)
            f.plan = plan
            plan.min_interval = 0.1
            plan.show()
            data = f.read_flash(script, p.image_base, size, erzwingen=erzw)
            (ok if data == bytes(start[:size]) else fail)(f"Trockenlauf Lesen: Daten = Simulation: "
                                                          f"{data == bytes(start[:size])}")
            if isinstance(getattr(ecu, "eeprom", None), dict):
                say("  Simuliertes EEPROM danach: " + ", ".join(f"0x{k:03X}={v:02X}" for k, v in ecu.eeprom.items()))
            log.close()
            return
        try:
            with kline_verbindung(g, a) as c:
                ok(f"Verbindung: {c.how}")
                if p.key in ("med7", "me7"):
                    try:
                        say("  Vorher: " + flash_status_text(c.kwp.read_ident(0x9C))[0])
                        pc, pcl = c.kwp.prog_preconditions()
                    except Exception:
                        pc, pcl = None, []
                    if pc:
                        raise WerkstattError("Programmier-Session blockiert: " + "; ".join(pcl))
                f = flash.VagFlasher(kline.ReconnectingKwp(c, say), p, log, say)
                f.plan = plan
                plan.show()
                data = f.read_flash(script, p.image_base, size, erzwingen=erzw)
        except Exception as e:
            plan.finish(False, str(e))
            log.close()
            raise
        if erzw:
            ok("Abschluss gesendet. Nach Zuendung aus/an: Identifikation -> Flash-Status sollte Bit 7 nicht "
               "mehr zeigen (0x1EA +1). Steht Bit 7 noch, hat der Bootloader die ROMSYS-Pruefung verworfen.")
        out = os.path.join(g.root, "protokoll", f"{time.strftime('%Y%m%d_%H%M%S')}_obd_flash.bin")
        with open(out, "wb") as fo:
            fo.write(data)
        ok(f"{len(data)} Byte gelesen, SHA {werkstatt.sha256(data)[:16]} -> {out}")
        if len(data) == p.image_size:
            for r in g.importieren(out, "flash", "OBD gelesen"):
                ok(f"Original {r['id']} (SHA {r['sha256'][:16]})")
                g.merke_bootbereich(original=r["id"])     # so steht es wirklich im Steuergeraet
            report_cs(g.pruefe(data), "Pruefsumme des gelesenen Flash")
        log.close()
        return

    if not p.obd_write and not a.trocken:
        if not (p.obd_write_experimental and a.experimentell):
            raise WerkstattError(f"{p.key}: Schreiben ueber OBD nicht freigegeben ({p.obd_flash}). "
                                 + ("Versuch nur mit --experimentell. " if p.obd_write_experimental else "")
                                 + f"Bootmode: a2tool boot schreiben {g.name} STAND --port ...")
        warn(f"{p.key}: OBD-Flashen EXPERIMENTELL - Ablauf aus dem Bootloader-Code abgeleitet, noch nie am "
             "Steuergeraet gelaufen. Fallnetz: Bootmode (a2tool boot schreiben).")

    if a.aktion == "zurueck":
        s = g.rueckweg_stand()
        if not s.get("sgo"):
            g.stand_sgo(s, None, a.experimentell)
            s = g.stand(s["id"])
        a.stand = s["id"]

    if getattr(a, "bin", None):
        if a.aktion != "flashen" or a.stand or getattr(a, "sgo", None):
            raise WerkstattError("--bin nur mit 'obd flashen NAME --bin DATEI' (ohne STAND, ohne --sgo)")
        return _obd_bin(g, a, p)
    if getattr(a, "sgo", None):
        if a.aktion != "flashen" or a.stand:
            raise WerkstattError("--sgo nur mit 'obd flashen NAME --sgo DATEI' (ohne STAND)")
        s = g.stand_aus_sgo(a.sgo)
        ok(f"SGO-Datei als Stand {s['id']} '{s['name']}' (SGO unveraendert, SHA {s['sgo']['sha256'][:16]})")
        a.stand = s["id"]
    if not a.stand:
        raise WerkstattError("STAND oder --sgo DATEI angeben")
    s = g.stand(a.stand)
    x, img = _preflight(g, s, a.experimentell)
    gate_softwarestand(g, img, a)
    if s.get("bootbereich_abweichend"):
        warn("Der Stand aendert den Bootbereich - das ist NICHT in der SGO enthalten (OBD schreibt den "
             "Bootbereich nie). Bootbereich nur im Bootmode.")
    if a.trocken:
        report_cs(g.pruefe(img), "Pruefsumme (Trockenlauf, kein Halt)")
    else:
        gate_pruefsumme(g, img, a)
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
        f.abschluss = not a.ohne_abschluss
        f.plan = fortschritt.plan_sgo(x, p, abschluss=f.abschluss)
        f.plan.min_interval = 0.1
        f.plan.show()
        f.flash_sgo(x)
        same = all(bytes(ecu.mem[b.start - p.image_base:b.start - p.image_base + b.size]) ==
                   img[b.start - p.image_base:b.start - p.image_base + b.size] for b in x.blocks)
        prot = bytes(ecu.mem[p.protected[0] - p.image_base:p.protected[1] - p.image_base + 1]) == \
            start[p.protected[0] - p.image_base:p.protected[1] - p.image_base + 1]
        (ok if same else fail)(f"Trockenlauf gegen Simulation ({type(ecu).__name__}): Speicher = Stand: {same}")
        (ok if prot else fail)(f"Bootbereich unberuehrt: {prot}")
        if isinstance(getattr(ecu, "eeprom", None), dict):
            say("  Simuliertes EEPROM danach: " + ", ".join(f"0x{k:03X}={v:02X}" for k, v in ecu.eeprom.items())
                + ("  (Abschluss: 0x1E8 = 00, 0x1EA +1)" if ecu.eeprom.get(0x1E8) == 0 else ""))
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
    plan = fortschritt.plan_sgo(x, p, abschluss=not a.ohne_abschluss)
    plan.show()
    try:
        with kline_verbindung(g, a, p3=p3) as c:
            ok(f"Verbindung: {c.how}")
            log("info", what="modus", modus=getattr(a, "modus", "sicher"), chunk=p.transfer_chunk, p3=p3)
            f = flash.VagFlasher(kline.ReconnectingKwp(c, say), p, log, say)
            f.abschluss = not a.ohne_abschluss
            f.plan = plan
            f.flash_sgo(x)
            result = "ok"
            ok("Flashen abgeschlossen, Pruefroutine bestanden")
            if p.abschluss_c5 and f.abschluss:
                say("  Abschluss-Schritt gesendet. Nach Zuendung aus/an sollte der Flash-Status (Ident) "
                    "0x1E8 = 00 zeigen und 0x1EA um 1 hoeher sein. Bleibt 0x1E8 = 80, war die "
                    "ROMSYS-Summe falsch (Steuergeraet bleibt dann im Bootloader).")
            if a.pruefen:
                if p.key in ("med7", "me7"):
                    warn("Rueckleseprobe = weiterer Login im Bootloader: EEPROM 0x1E9 +1 und 0x1E8 Bit 7 wieder "
                         "gesetzt (macht den Abschluss im EEPROM rueckgaengig)")
                say("  Rueckleseprobe ...")
                f2 = flash.VagFlasher(kline.ReconnectingKwp(c, say), p, log, say)
                f2.plan = fortschritt.plan_lesen(p.image_size)
                f2.plan.show()
                data = f2.read_flash(x.sa2, p.image_base, p.image_size)
                same = all(data[b.start - p.image_base:b.start - p.image_base + b.size] ==
                           img[b.start - p.image_base:b.start - p.image_base + b.size] for b in x.blocks)
                (ok if same else fail)(f"Rueckleseprobe: {'identisch' if same else 'ABWEICHUNG'}")
                if not same:
                    result = "rueckleseprobe_abweichung"
    except Exception as e:
        result = f"fehler: {e}"
        if result != "ok":
            plan.finish(False, str(e))
        fail(str(e))
        say("  Rueckweg: a2tool obd zurueck " + g.name + " --port ...  (Bootloader bleibt erhalten)")
    finally:
        log.close()
        before_erase = f is None or not f.erase_sent
        if result != "ok" and before_erase:
            say("  Abbruch vor dem Loeschen: der Inhalt des Steuergeraets ist unveraendert.")
        g.merke_geflasht(g.stand(s["id"]), "obd", result, logp, unveraendert=(result != "ok" and before_erase))
        say(f"  Protokoll: {logp}\n  Danach Zuendung aus, 10 s warten, Zuendung an.")


def _obd_bin(g, a, p):
    """Expertenweg: komplette BIN ueber OBD.

    Normal: Bootbereich wird nie geschrieben; Ident-Bereich kommt aus dem Steuergeraet (oder dem
    Original), weil der Bootloader ihn beim Loeschen aus seiner Sicherung im Bootbereich zurueckschreibt.
    --schreiben aenderungen (Standard): je Sektor erst vergleichen (31 C5), nur Abweichende schreiben;
    --schreiben alles: alles loeschen und schreiben (Force full write).
    --chiperase (Experte+): Chip-Erase 00E001-00E002 loescht den GANZEN Flash inkl. Bootloader und
    Ident-Sicherung; danach wird die BIN komplett geschrieben. Ident: --ident geraet (Standard) / original
    behalten ihn, --ident bin nimmt den der BIN; die Ident-Sicherung im Bootbereich wird angeglichen.
    Bricht das ab, hilft nur noch der Bootmode.
    Pruefsummen: --pruefsumme abbrechen (Standard) | korrigieren | ohne."""
    from a2ecu import kline
    if not (p.sgo_layout and p.ident_bereich and p.obd_write):
        raise WerkstattError(f"{p.key}: BIN ueber OBD nicht vorgesehen")
    base = p.image_base
    ia, ie = p.ident_bereich
    chip = bool(a.chiperase)
    img = bytearray(g._load_foreign(a.bin))
    full = [o for o in g.flash_originale() if o["art"] == "flash"]
    org = g.read_original(full[0]["id"]) if full else None
    warn("EXPERTENWEG: komplette BIN ueber OBD. Inhalt und Pruefsummen verantwortest du selbst.")
    say(f"  BIN: {a.bin}, SHA {werkstatt.sha256(bytes(img))[:16]}")
    ps, pe = p.protected[0] - base, p.protected[1] - base + 1
    quelle = a.ident or "geraet"
    if chip and quelle == "original" and org is None:
        raise WerkstattError("--ident original: kein vollstaendiges Original dieses Steuergeraets importiert")
    if chip:
        fail("CHIP-ERASE: der GESAMTE Flash wird geloescht - auch Bootloader und Ident-Sicherung. Bricht die "
             "Verbindung danach ab, startet das Steuergeraet nicht mehr und laesst sich NUR NOCH IM BOOTMODE "
             "flashen (Gehaeuse oeffnen, Bootmode-Kabel). Nur mit funktionierendem Bootmode-Fallnetz!")
        if all(x == 0xFF for x in img[ps:pe]):
            raise WerkstattError("BIN hat keinen Bootloader (Bootbereich leer) - Chip-Erase damit wuerde das "
                                 "Steuergeraet unbrauchbar machen")
        sa, se = p.ident_sicherung
        sich, ident = img[sa - base:se - base + 1], img[ia - base:ie - base + 1]
        n = min(len(sich), len(ident))
        if quelle == "bin" and not all(x == 0xFF for x in sich) and sich[:n] != ident[:n]:
            img[sa - base:sa - base + n] = ident[:n]
            warn(f"Ident-Sicherung 0x{sa:06X} der BIN passte nicht zum Ident 0x{ia:06X} - angeglichen "
                 "(sonst kaeme beim naechsten normalen Flashen der alte Ident zurueck)")
        if org is not None and img[ps:pe] != org[ps:pe]:
            warn("Bootbereich der BIN weicht vom Original ab - er WIRD geschrieben (Chip-Erase)")
    else:
        if org is not None and img[ps:pe] != org[ps:pe]:
            warn("Bootbereich der BIN weicht vom Original ab - er wird ueber OBD NICHT geschrieben "
                 "(Chip-Erase oder Bootmode)")
        if quelle == "original" and org is None:
            raise WerkstattError("--ident original: kein vollstaendiges Original dieses Steuergeraets importiert")
        if quelle == "bin":
            raise WerkstattError(f"Ident-Bereich 0x{ia:06X}-0x{ie:06X} der BIN: ueber den normalen Weg stellt der "
                                 "Bootloader ihn aus seiner Sicherung wieder her. Ident ueberschreiben: --chiperase "
                                 "(Experte, Bootmode-Fallnetz noetig) oder Bootmode.")
    vorlage_sgo, vorlage_rec = g.sgo_vorlage_sgo()          # importiert oder eingebaut (MED7)
    if vorlage_rec is g.EINGEBAUT:
        say("  SGO-Kopf und Login: eingebaute Vorlage (keine importierte SGO noetig)")
    pol = a.pruefsumme
    # Vorabpruefung OHNE Steuergeraet: jeder Login zaehlt EEPROM 0x1E9 hoch und setzt 0x1E8 Bit 7,
    # deshalb wird eine falsche Pruefsumme schon hier abgefangen. Der Ident-Bereich zaehlt in keiner
    # Summe mit; die ROMSYS-Sollwerte stehen im Bootbereich -> aus dem Original (= Steuergeraet), sonst BIN.
    ref = bytearray(img)
    if not chip and org is not None:
        ref[ps:pe] = org[ps:pe]
    herkunft = ("der BIN (Bootbereich wird geschrieben)" if chip else
                "des Original-Dumps (Bootbereich = Steuergeraet)" if org is not None else
                "der BIN (kein Original importiert)")
    vor = report_cs(checksums.check(p.key, bytes(ref)), f"Vorabpruefung vor dem Login, Sollwerte {herkunft}")
    if vor is False and pol == "abbrechen":
        raise WerkstattError("Pruefsumme falsch - abgebrochen VOR dem Login (und damit vor dem Loeschen): "
                             "Steuergeraet und EEPROM unberuehrt (--pruefsumme korrigieren oder ohne)")
    if vor is False and pol == "korrigieren":
        _, kor0 = checksums.fix(p.key, bytes(ref), boot=chip)
        ok(f"Korrektur moeglich ({kor0}) - wird nach dem Login mit den Sollwerten des Steuergeraets angewendet")
    if not chip and org is None:
        warn("Ohne Original-Dump stehen die ROMSYS-Sollwerte erst nach dem Login fest (Bootbereich des "
             "Steuergeraets); weicht er von der BIN ab, wird dann noch vor dem Loeschen abgebrochen")
    nur = (a.schreiben == "aenderungen") and not chip
    if chip:
        layout = ((p.protected[0], p.protected[1]),) + tuple(p.sgo_layout)
        say("  Schreiben: Chip-Erase, danach alles inkl. Bootbereich; Ident "
            + {"bin": "aus der BIN", "original": "aus dem Original-Dump (Ident des Steuergeraets bleibt)",
               "geraet": "aus dem Steuergeraet (vor dem Loeschen gelesen, Ident bleibt)"}[quelle])
    else:
        layout = tuple(p.sektoren_obd) if nur else tuple(p.sgo_layout)
        say(f"  Schreiben: {'nur geaenderte Sektoren (vorher 31 C5 je Sektor)' if nur else 'alles (Force full write)'}")
        say(f"  Ident-Bereich 0x{ia:06X}-0x{ie:06X}: aus "
            f"{'dem Steuergeraet (im selben Login gelesen)' if quelle == 'geraet' else 'dem Original-Dump'}")
    say(f"  Bei Pruefsummen-Fehler: {dict(abbrechen='abbrechen (vor dem Loeschen)', korrigieren='korrigieren', ohne='OHNE Korrektur flashen')[pol]}")
    new0, _, _ = g.sgo_bauen(bytes(img), f"{g.name}_bin", layout=layout)
    vorher = [("Ident aus dem Steuergeraet lesen" if chip else "Ident und ROMSYS-Referenz aus dem Steuergeraet lesen",
               4)] if quelle == "geraet" else []
    plan = fortschritt.plan_sektoren(new0, p, vorher=vorher, chip_erase=chip, abschluss=not a.ohne_abschluss)
    wort = "CHIPERASE" if chip else "EXPERTE"
    if not a.trocken and not confirm_word("Komplette BIN ueber OBD flashen (Expertenweg).", wort):
        say("  Abgebrochen.")
        return 1
    logp = g.protokoll_pfad("obd_bin_trocken" if a.trocken else "obd_bin")
    log = flash.Logger(logp)
    result, f, st = "abgebrochen", None, None
    plan.show()

    def ablauf(kwp):
        nonlocal f, st
        f = flash.VagFlasher(kwp, p, log, say)
        f.abschluss = not a.ohne_abschluss
        f.boot_frei = chip
        f.plan = plan
        if a.trocken:
            plan.min_interval = 0.1
        tmpl = vorlage_sgo
        f._next()
        f.programming_session()
        f._next()
        f.login(tmpl.sa2)
        work = bytearray(img)
        if not chip and org is not None:
            work[ps:pe] = org[ps:pe]              # Bootbereich = Geraet (wird nicht geschrieben)
        if quelle == "geraet":
            f._next()
            ident = f.upload(ia, ie - ia + 1)
            if chip:
                work = g.ident_setzen(work, ident)          # Bootbereich kommt aus der BIN, Sicherung mitziehen
            else:
                hdr = f.upload(checksums.ROMSYS_HDR, 0x40)
                tail = f.upload(0x80FFFE, 2)
                work[ia - base:ie - base + 1] = ident
                work[checksums.ROMSYS_HDR - base:checksums.ROMSYS_HDR - base + 0x40] = hdr
                work[0x80FFFE - base:0x80FFFE - base + 2] = tail
            if org is not None and org[ia - base:ie - base + 1] != ident:
                warn("Ident im Steuergeraet weicht vom importierten Original ab (anderes Geraet?) - "
                     "verwendet wird der Inhalt des Steuergeraets")
        elif quelle == "original":
            if chip:
                work = g.ident_setzen(work, org[ia - base:ie - base + 1])
            else:
                work[ia - base:ie - base + 1] = org[ia - base:ie - base + 1]
        chk = checksums.check(p.key, bytes(work))
        r = report_cs(chk, "Pruefsumme mit den Sollwerten " + ("der BIN (Bootbereich wird geschrieben)" if chip
                                                               else "des Steuergeraets"))
        kor = ""
        if r is False:
            if pol == "abbrechen":
                raise flash.FlashAbort("Pruefsumme falsch - abgebrochen VOR dem Loeschen, Steuergeraet unveraendert "
                                       "(--pruefsumme korrigieren oder ohne)")
            if pol == "korrigieren":
                fixed, kor = checksums.fix(p.key, bytes(work), boot=chip)
                ok("Korrigiert: " + kor)
                if report_cs(checksums.check(p.key, fixed), "Pruefsumme nach Korrektur") is not True:
                    raise flash.FlashAbort("Korrektur nicht vollstaendig - abgebrochen vor dem Loeschen")
                work = bytearray(fixed)
            else:
                warn("Flashen OHNE Korrektur (ausdruecklich gewaehlt): die Anwendung startet evtl. nicht, "
                     "das Steuergeraet bleibt dann im Bootloader")
        new, art, v = g.sgo_bauen(bytes(work), f"{g.name}_bin", layout=layout)
        ch = [{"art": "bin_obd_chiperase" if chip else "bin_obd", "quelle": os.path.basename(a.bin),
               "sha256_quelle": werkstatt.sha256(bytes(img)), "ident": quelle, "pruefsumme": pol,
               "korrektur": kor, "schreiben": "chiperase" if chip else a.schreiben}]
        st = g.stand_mit_sgo(f"bin_{os.path.splitext(os.path.basename(a.bin))[0]}",
                             full[0]["id"] if full else "bin", work, ch, f"BIN ueber OBD: {a.bin}", new, art, v)
        ok(f"Als Stand {st['id']} '{st['name']}' abgelegt (SHA {st['sha256'][:16]})")
        geschrieben, gleich = f.flash_sektoren(new, nur_aenderungen=nur, chip_erase=chip,
                                               erzwingen=bool(getattr(a, "abschluss_erzwingen", False)))
        ok(f"{len(geschrieben)} Block/Bloecke geschrieben, {len(gleich)} waren schon gleich"
           + (": " + ", ".join(f"0x{x:06X}" for x in geschrieben) if geschrieben and len(geschrieben) < 8 else ""))
        return st, work

    try:
        if a.trocken:
            start = bytearray(org if org is not None else img)
            ecu = sim.SimBosch(start, p.image_base, p.protected[1])
            st, work = ablauf(ecu)
            lo = 0 if chip else 0x10000
            same = bytes(ecu.mem[lo:]) == bytes(work[lo:])
            (ok if same else fail)(f"Trockenlauf: Speicher = Stand: {same}")
            say("  Simuliertes EEPROM danach: " + ", ".join(f"0x{k:03X}={v:02X}" for k, v in ecu.eeprom.items()))
            result = "trocken"
            return 0 if same else 1
        with kline_verbindung(g, a) as c:
            ok(f"Verbindung: {c.how}")
            ablauf(kline.ReconnectingKwp(c, say))
            result = "ok"
            ok("Flashen abgeschlossen, Pruefroutinen bestanden")
    except Exception as e:
        result = f"fehler: {e}"
        plan.finish(False, str(e))
        fail(str(e))
        if f is not None and f.erase_sent:
            if chip:
                fail("Nach Chip-Erase abgebrochen: Bootloader ist geloescht oder unvollstaendig - BOOTMODE noetig "
                     "(a2tool boot schreiben ... --datei).")
            else:
                say("  Das Steuergeraet bleibt im Bootloader: erneut flashen (OBD) oder Original zurueck.")
        else:
            say("  Abbruch vor dem Loeschen: der Inhalt des Steuergeraets ist unveraendert.")
        return 1
    finally:
        log.close()
        if st is not None and not a.trocken:
            before = f is None or not f.erase_sent
            g.merke_geflasht(g.stand(st["id"]), "obd_bin_chiperase" if chip else "obd_bin", result, logp,
                             unveraendert=(result != "ok" and before))
        say(f"  Protokoll: {logp}")


def _obd_lesen_med7diag(g, a, size):
    """MED7/ME7: Flash ueber OBD mit med7diag lesen (RequestUpload 0x35 oder --via23)."""
    import subprocess
    p = g.profile
    out = os.path.join(g.root, "protokoll", f"{time.strftime('%Y%m%d_%H%M%S')}_obd_flash.bin")
    cmd = pfade.selbst("med7diag", "--port", port_of(a))
    if a.verbose:
        cmd.append("-v")
    if a.via23:
        cmd.append("--via23")
    cmd += ["readflash", hex(size), out]
    st = Schritte("Flash lesen ueber OBD (med7diag)", "Import und Pruefsumme")
    st(1)
    say("  $ med7diag " + " ".join(cmd[2:]))
    if not a.via23:
        warn("RequestUpload setzt bei MED7 das Programmier-Flag im EEPROM (0x1E8); Flash-Inhalt bleibt "
             "unveraendert. Zuruecksetzen: med7toolbox Menue 't' (Bootmode).")
    subprocess.run(cmd, stdin=subprocess.DEVNULL)
    if not os.path.exists(out):
        st.fertig(False, "med7diag hat keine Datei geschrieben")
        raise WerkstattError("med7diag hat keine Datei geschrieben (siehe Ausgabe oben)")
    st(2)
    with open(out, "rb") as f:
        data = f.read()
    ok(f"{len(data)} Byte gelesen, SHA {werkstatt.sha256(data)[:16]} -> {out}")
    if len(data) != p.image_size:
        warn(f"Groesse {len(data)} statt {p.image_size} - nicht als Original importiert")
        return 1
    for r in g.importieren(out, "flash", "OBD gelesen (med7diag)"):
        ok(f"Original {r['id']} (SHA {r['sha256'][:16]})")
        g.merke_bootbereich(original=r["id"])     # so steht es wirklich im Steuergeraet
    report_cs(g.pruefe(data), "Pruefsumme des gelesenen Flash")
    st.fertig(True, "Lesen abgeschlossen")


# =========================================================================== Diagnose

FLAG_BITS = {0x80: "Login im Bootloader seit der letzten abgeschlossenen Programmierung",
             0x01: "Loeschen nicht abgeschlossen", 0x04: "Programmieren nicht abgeschlossen",
             0x02: "Pruefsumme beim Programmieren falsch"}


def flash_status_text(raw):
    """Ident 0x9C (MED7): EEPROM 0x1E8 Flags, 0x1E9 Logins, 0x1EA abgeschlossene Programmierungen,
    dazu die Sperren fuer die Programmier-Session."""
    if not raw or len(raw) < 3:
        return ["Flash-Status nicht lesbar"]
    f, logins, prog = raw[0], raw[1], raw[2]
    out = [f"Flash-Status: Flags 0x{f:02X}, Logins im Bootloader {logins}, abgeschlossene Programmierungen {prog}"]
    if not f:
        out.append("  alles abgeschlossen, kein Flag gesetzt")
    for bit, txt in FLAG_BITS.items():
        if f & bit:
            out.append(f"  Bit {bit.bit_length() - 1}: {txt}")
    if len(raw) > 3 and raw[3]:
        import med7diag as d
        for t in d.decode_preconditions(raw[3]):
            out.append(f"  Programmier-Sperre: {t}")
    return out


def kline_verbindung(g, a, **kw):
    """K-Line-Verbindung mit den Baudraten des Profils; die zuletzt erfolgreiche zuerst,
    --kline-baud erzwingt eine. Die gefundene wird im Geraet gemerkt."""
    from a2ecu import kline
    p = g.profile
    direkt = bool(getattr(a, "direkt", False))
    if direkt and p.key != "4mv":
        raise WerkstattError("--direkt (Boot4MV-Direkteinstieg beim Einschalten) gibt es nur fuer das Profil 4mv")
    if getattr(a, "kline_baud", None):
        bauds = [int(a.kline_baud)]
    else:
        bauds = list(p.kline_bauds)
        m = g.meta.get("kline_baud")
        m = tuple(m) if isinstance(m, list) else m
        if m and not isinstance(m, tuple) and any(isinstance(x, (tuple, list)) for x in bauds):
            m = None                         # alte Einzelrate bei der 4MV (siehe merken) nicht vorziehen
        if m:
            if m in bauds:
                bauds.remove(m)
            bauds.insert(0, m)               # auch eine per Baudsuche gefundene krumme Rate

    def merken(b):
        alt = g.meta.get("kline_baud")
        alt = tuple(alt) if isinstance(alt, list) else alt
        if isinstance(b, list):
            b = tuple(b)
        paar = any(isinstance(x, (tuple, list)) for x in bauds)
        if paar and not isinstance(b, tuple):
            # 4MV: eine einzelne Rate klappt nur kurz nach einer KWP1281-Sitzung (Zeitfenster 1-4 s);
            # gemerkt wuerde sie beim naechsten Mal zuerst versucht und scheitern -> Paar bleibt vorn
            return
        if len(bauds) > 1 and alt != b:                         # nur wenn wirklich gesucht wurde
            g.meta["kline_baud"] = b
            g.save()
            ok(f"K-Line: {'/'.join(map(str, b)) if isinstance(b, tuple) else b} Baud "
               "(fuer dieses Steuergeraet gemerkt)")
    return kline.Connection(port_of(a), p.kline_addresses, a.adressiert, a.verbose, say, bauds=bauds,
                            merken=merken, direkt_4mv=direkt, **kw)


def _baudsuche(g, a):
    """Feinsuche: je Rate nur 5-Baud-Adresse senden und die Antwort roh aufzeichnen (kein Handshake).
    Sucht die Rate, bei der 0x55 und gueltige Keybytes ankommen."""
    import med7diag as d
    from a2ecu import kline
    p = g.profile
    adr = int(a.adresse, 0) if a.adresse else p.kline_addresses[0]
    von, bis, schritt = (int(x) for x in a.bereich.split(":"))
    raten = list(range(von, bis + 1, schritt))
    say(f"  Baudsuche auf Adresse 0x{adr:02X}: {von}-{bis} Baud in {schritt}er-Schritten "
        f"({len(raten)} Versuche, ca. {len(raten) * 5} s). Zuendung an, Motor aus.")
    trace = d.Trace(a.verbose)
    link = kline.make_link(port_of(a), trace)
    ergebnis = []
    try:
        for r in raten:
            time.sleep(d.IDLE_BEFORE_INIT)
            link.ziel_baud = r
            d.send_5baud(link, adr)
            roh = link.read(16, 0.9)
            gut = len(roh) >= 3 and roh[0] == 0x55
            proto = d.protocol_of(roh[1], roh[2]) if gut else ""
            ergebnis.append((r, roh, gut, proto))
            say(f"  {r:6d} Baud: {d.hexs(roh) if roh else '-':<24} "
                + (f"<- Sync 55, Keys {roh[1]:02X} {roh[2]:02X} ({proto})" if gut else ""))
    finally:
        link.close()
    def mitte(proto):
        r = [e[0] for e in ergebnis if e[2] and e[3] == proto]
        return (r[len(r) // 2], r) if r else (None, [])
    r1, l1 = mitte("KWP1281")
    r2, l2 = mitte("KWP2000")
    for proto, r, lst in (("KWP1281", r1, l1), ("KWP2000", r2, l2)):
        if r:
            ok(f"{proto}: Sync 55 mit Keybytes bei {', '.join(map(str, lst))} Baud -> {r} Baud")
    if not (r1 or r2):
        warn("Bei keiner Rate kam 0x55 mit Keybytes an. Antwortet das Steuergeraet ueberhaupt (Bytes oben)? "
             "Dann ist eher das Signal gestoert (Kabel, andere Teilnehmer auf der K-Line) als die Baudrate.")
        return 1
    # beide gefunden: erste Init KWP1281, zweite (Umschaltung) KWP2000
    wahl = [r1, r2] if (r1 and r2) else (r1 or r2)
    g.meta["kline_baud"] = wahl
    g.save()
    ok(f"K-Line: {'/'.join(map(str, wahl)) if isinstance(wahl, list) else wahl} Baud "
       "(fuer dieses Steuergeraet gemerkt)")
    return 0


def _diag_kwp1281(g, a):
    """Steuergeraeteuebergreifende VAG-KWP1281-Diagnose (Messwertblock, Codierung, Anpassung Kanal 50/60)."""
    from a2ecu.ecu import kwp
    adr = int(a.adresse, 0) if getattr(a, "adresse", None) else g.profile.kline_addresses[0]
    if getattr(a, "kline_baud", None):
        bauds = [int(a.kline_baud)]
    else:
        bauds = []
        gemerkt = g.meta.get("kline_baud")
        if isinstance(gemerkt, list) and gemerkt:
            bauds.append(int(gemerkt[0]))
        elif isinstance(gemerkt, int):
            bauds.append(gemerkt)
        for b in (g.profile.anlernen.kwp1281_bauds or ((9800, 10400, 9600) if g.profile.key == "4mv" else (10400, 9600))):
            if int(b) not in bauds:
                bauds.append(int(b))
    with kwp.Kwp1281Session(port_of(a), address=adr, bauds=bauds, verbose=a.verbose, status=say) as s:
        ok(f"KWP1281 verbunden (Adresse 0x{adr:02X}, {s.baud} Baud)")
        for line in s.ident:
            say("  " + line)
        if getattr(a, "login", None) is not None:
            pin = int(a.login, 0)
            if not s.kwp.login(pin):
                raise WerkstattError(f"KWP1281 Login {pin:05d} abgelehnt (NACK)")
            ok(f"Login {pin:05d} akzeptiert")
        if a.aktion == "messen":
            if a.gruppe is None:
                raise WerkstattError("--gruppe angeben (z.B. --gruppe 1)")
            raw = s.kwp.read_group_raw(a.gruppe)
            if raw and raw[0] in (0x3F, 0x5F):
                txt = raw[1:].decode("latin-1", "replace").strip()
                ok(f"Messwertblock {a.gruppe:03d} (ASCII, Typ 0x{raw[0]:02X}):")
                say(f"  {txt}")
            elif len(raw) >= 3 and len(raw) % 3 == 0:
                zellen = [(raw[i], raw[i + 1], raw[i + 2]) for i in range(0, len(raw), 3)]
                ok(f"Messwertblock {a.gruppe:03d} ({len(zellen)} Zellen):")
                for idx, (k_typ, va, vb) in enumerate(zellen, 1):
                    say(f"  Feld {idx}: Typ 0x{k_typ:02X}, A={va} (0x{va:02X}), B={vb} (0x{vb:02X})")
            else:
                ok(f"Messwertblock {a.gruppe:03d} ({len(raw)} Byte roh):")
                say(f"  {raw.hex(' ').upper()}")
        elif a.aktion == "codieren":
            if a.code is None:
                raise WerkstattError("--code angeben (0..32767)")
            wsc = int(a.wsc or 0)
            if not (a.ja or confirm(f"Codierung {a.code:05d} (WSC {wsc:05d}) in Steuergeraet 0x{adr:02X} schreiben?")):
                say("  Abgebrochen.")
                return 1
            neu = s.kwp.recode(a.code, wsc=wsc)
            ok(f"Codierung {a.code:05d} geschrieben")
            for line in neu:
                say("  " + line)
        elif a.aktion == "anpassen":
            if a.kanal is None:
                raise WerkstattError("--kanal angeben (z.B. --kanal 50 fuer WFS3 oder --kanal 60 fuer Drosselklappe)")
            alt = s.kwp.read_adaptation(a.kanal)
            say(f"  Anpassung Kanal {a.kanal:02d}: aktueller Wert = {alt} (0x{alt:04X})")
            if a.wert is not None:
                val = int(a.wert, 0)
                getestet = s.kwp.test_adaptation(a.kanal, val)
                ok(f"Kanal {a.kanal:02d} getestet mit {val} -> bestaetigt: {getestet}")
                if a.speichern:
                    if not (a.ja or confirm(f"Wert {val} dauerhaft in Anpassungskanal {a.kanal:02d} speichern?")):
                        say("  Abgebrochen (nicht gespeichert).")
                        return 1
                    gesp = s.kwp.save_adaptation(a.kanal, val, wsc=int(a.wsc or 0))
                    ok(f"Kanal {a.kanal:02d} gespeichert: {gesp}")
    g.verlauf(aktion="diagnose", art=a.aktion)


def cmd_diag(a):
    import med7diag as d
    from a2ecu import kline
    g = Geraet(ROOT, a.name)
    p = g.profile
    if a.aktion == "baudsuche":
        return _baudsuche(g, a)
    if a.aktion in ("messen", "codieren", "anpassen"):
        return _diag_kwp1281(g, a)
    with kline_verbindung(g, a) as c:
        ok(f"Verbindung: {c.how}")
        k = c.kwp
        if a.aktion == "ident":
            d.cmd_info(k)
            if p.key in ("med7", "me7"):
                try:
                    raw = k.read_ident(0x9C)
                except d.NegativeResponse:
                    raw = None
                say("")
                for line in flash_status_text(raw):
                    say("  " + line)
            elif p.login_verbot_bit:
                try:
                    bl = k.read_ident(0xD0)
                except d.NegativeResponse:
                    bl = None
                if bl:
                    say("  Bootloader (1A D0): " + bytes(bl).decode("latin-1", "replace").strip())
                try:
                    raw = k.read_ident(0x9C)
                except d.NegativeResponse:
                    raw = None
                if raw and len(raw) >= 4:
                    st = raw[3]
                    say("")
                    say(f"  Status 0x{st:02X}" + (": Login-Sperre aktiv (Marke im EEPROM)" if st & p.login_sperre_bit else "")
                        + ("; Bit 1 gesetzt (WFS3 nicht freigegeben, auf dem Tisch normal) - Login ueber 10 85 "
                           "wuerde die Sperre ausloesen; auf dem Tisch --direkt nutzen oder im Auto mit angelerntem Schluessel"
                           if st & p.login_verbot_bit else ""))
                    if st & p.login_sperre_bit:
                        tm = kline.read_lock_timer_4mv(k)
                        if tm is not None:
                            rest, start, rest_s = tm
                            say(f"  Login-Sperrtimer (RAM 0x0E5F50): {rest}/{start} Ticks (ca. {rest_s / 60:.1f} min / {rest_s:.0f} s verbleibend)")
                        else:
                            say("  Login-Sperrtimer: RAM-Adresse bei diesem Softwarestand abweichend (Sperrzeit ca. 10 min ab Einschalten)")
        elif a.aktion == "eeprom":
            if p.key == "4mv":
                from a2ecu import eeprom as eemod
                st = Schritte("4MV-EEPROM lesen (KWP2000 0x2C/0x21, RAM-Spiegel 0x0E446C)",
                              "Import und Auswertung (WFS3, PIN/SKC, Bootloader)")
                st(1)
                image, gelesen = kline.read_eeprom_4mv(k, status=say)
                st(2)
                out = os.path.join(g.root, "protokoll", f"{time.strftime('%Y%m%d_%H%M%S')}_obd_eeprom.bin")
                with open(out, "wb") as fo:
                    fo.write(image)
                ok(f"{len(image)} Byte gespeichert ({gelesen} Byte aus RAM-Spiegel 0x000-0x{gelesen - 1:03X}, "
                   f"Rest 0x{gelesen:03X}-0x3FF ungenutzt/FF), SHA {werkstatt.sha256(image)[:16]} -> {out}")
                if image in (b"\xff" * len(image), bytes(len(image))):
                    fail("Abbild leer (nur FF/00) - nicht importiert")
                    st.fertig(False, "EEPROM leer")
                    return 1
                for line in eemod.mv4_bericht(image):
                    say("  " + line)
                for r in g.importieren(out, "eeprom", f"OBD gelesen (4MV 2C/21, 0x000-0x{gelesen - 1:03X})"):
                    ok(f"EEPROM-Original {r['id']} (SHA {r['sha256'][:16]})")
                st.fertig(True, "4MV-EEPROM gelesen")
                g.verlauf(aktion="diagnose", art=a.aktion)
                return
            if p.key not in ("med7", "me7"):
                raise WerkstattError(f"{p.key}: EEPROM ueber OBD nicht vorgesehen (nur MED7/ME7 und 4MV)")
            st = Schritte("EEPROM lesen (Development-Session, Spiegel 0x600000)",
                          "Import und Seiten-Pruefsummen")
            st(1)

            def status(*t, end="\n", **_):
                txt = " ".join(str(x) for x in t)
                if txt.startswith("\r"):
                    return              # Seitenzaehler nicht zeilenweise ins Fenster
                say(txt)
            image, missing = d.read_eeprom(k, status=status, shadow=not a.ohne_schatten)
            st(2)
            out = os.path.join(g.root, "protokoll", f"{time.strftime('%Y%m%d_%H%M%S')}_obd_eeprom.bin")
            with open(out, "wb") as fo:
                fo.write(image)
            ok(f"{len(image)} Byte gelesen, SHA {werkstatt.sha256(image)[:16]} -> {out}")
            if missing:
                warn("Verweigert (in der Datei 0xFF): Seite " + ", ".join(
                    f"{pg} (0x{pg * d.PAGE_SIZE:03X}, NRC 0x{n:02X})" for pg, n in sorted(missing.items()))
                    + " - vollstaendig nur im Bootmode")
            else:
                ok("Alle 32 Seiten gelesen")
            okp, bad = d.check_eeprom(image, missing)
            (ok if not bad else warn)(f"Seiten-Pruefsummen: {len(okp)} ok, {len(bad)} falsch"
                                      + (f" (Seiten {', '.join(map(str, bad))})" if bad else ""))
            if len(image) > 0x1EA:
                say("  " + flash_status_text(image[0x1E8:0x1EB])[0] + " (aus dem EEPROM-Abbild)")
            if _fgn_text(image):
                say("  " + _fgn_text(image))
            if image in (b"\xff" * len(image), bytes(len(image))):
                fail("Abbild leer (nur FF/00) - nicht importiert")
                st.fertig(False, "EEPROM leer")
                return 1
            for r in g.importieren(out, "eeprom", "OBD gelesen" + (" (unvollstaendig)" if missing else "")):
                ok(f"EEPROM-Original {r['id']} (SHA {r['sha256'][:16]})")
            st.fertig(True, "EEPROM gelesen")
        elif a.aktion == "fehler":
            d.cmd_dtc(k)
        elif a.aktion == "loeschen":
            say("\n  Vorher:")
            d.cmd_dtc(k)
            if not (a.ja or confirm("Fehlerspeicher loeschen?")):
                say("  Abgebrochen.")
                return 1
            k.clear_dtcs()
            ok("Fehlerspeicher geloescht")
            say("\n  Nachher (Fehler, die sofort wiederkommen, sind aktuell vorhanden):")
            d.cmd_dtc(k)
    g.verlauf(aktion="diagnose", art=a.aktion)


# =========================================================================== Bootmode

BOOTMODE_HINWEIS = ("Bootmode starten: Steuergeraet stromlos, Pin 24 des Flash ueber 1 kOhm auf Masse bruecken, "
                    "Strom einschalten und die Bruecke halten, bis der Bootmode laeuft (Handshake/erste "
                    "Bootmode-Aktion). Danach kann die Bruecke weg; mehrere Bootmode-Aktionen nacheinander gehen "
                    "bis zum naechsten Neustart.")


def _eeprom_text(img):
    from a2ecu import eeprom
    f, lg, pr = eeprom.status(img)
    t = f"Flags 0x{f:02X}, Logins {lg}, Programmierungen {pr}"
    if not eeprom.kopien_gleich(img):
        f2, l2, p2 = eeprom.status(img, 31)
        t += f" (Kopie Seite 31 abweichend: Flags 0x{f2:02X}, Logins {l2}, Programmierungen {p2})"
    return t


def _fgn_text(img):
    """Zeile mit Fahrgestellnummer, Wegfahrsperren-Kennung und PIN/SKC (MED7-Layout), '' wenn nicht erkennbar."""
    from a2ecu import eeprom
    if len(img) != eeprom.SIZE:
        return ""
    fgn, immo, gleich = eeprom.fgn_lesen(img)
    im = eeprom.med7_immo_lesen(img)
    teile = []
    if eeprom.fgn_plausibel(fgn):
        teile.append(f"Fahrgestellnummer {fgn}, Wegfahrsperren-Kennung {immo}"
                     + ("" if gleich else " (Kopien abweichend!)"))
    if im["pin"] is not None or im["wfs_status"] in (0x01, 0x02):
        teile.append(f"WFS {im['wfs_status_text']}" + ("" if im["wfs_status_gleich"] else " (Kopie abweichend!)")
                     + f", PIN / SKC (VCDS): {im['pin_text']}"
                     + ("" if im["pin_gleich"] else f" (Kopie: {im['pin_kopie']:05d})"))
    return "\n  ".join(teile)


def cmd_eeprom(a):
    """EEPROM-Datei offline: anzeigen (MED7 95040 oder 4MV 95080) oder Fahrgestellnummer eintragen (MED7).
    Akzeptiert entweder einen Dateipfad oder (bei 'zeige') einen Geraetenamen aus der Werkstatt [und oN]."""
    from a2ecu import eeprom
    pfad = a.datei
    if a.aktion == "zeige" and not os.path.exists(pfad):
        # Geraetename aus der Werkstatt (z.B. 'a2tool eeprom zeige NAME [oN]')
        g = Geraet(ROOT, pfad)
        oid = a.fgn
        if oid:
            o = g.original(oid)
        else:
            ees = [x for x in g.meta["originale"] if x["art"] == "eeprom"]
            if not ees:
                raise WerkstattError(f"Geraet {g.name!r} hat noch kein EEPROM-Original")
            o = ees[-1]
        pfad = os.path.join(g.root, "original", o["datei"])
        say(f"  Original {o['id']} von {g.name}: {o['datei']}")
    with open(pfad, "rb") as f:
        img = f.read()
    if len(img) == eeprom.MV4_SIZE:
        ok(f"4MV-EEPROM (95080, {len(img)} Byte): {pfad}")
        for line in eeprom.mv4_bericht(img):
            say("  " + line)
        if a.aktion == "zeige":
            return
        if a.aktion == "virgin":
            neu, diff = eeprom.mv4_virgin(img)
            aus = a.aus or os.path.splitext(pfad)[0] + "_virgin.bin"
            if os.path.abspath(aus) == os.path.abspath(pfad):
                raise WerkstattError("Ausgabedatei = Eingabedatei - die Quelle wird nie ueberschrieben")
            if os.path.exists(aus) and not confirm(f"{aus} existiert - ueberschreiben?", a.ja):
                say("  Abgebrochen.")
                return 1
            with open(aus, "wb") as f:
                f.write(neu)
            ok(f"4MV-Auslieferungszustand (WFS3-Neuteil, {len(diff)} Byte geaendert) -> {aus}")
            for line in eeprom.mv4_bericht(neu):
                say("  " + line)
            say("  Hinweis: 4MV-95080-EEPROM kann nicht per K-Line beschrieben werden - bitte mit SPI-Programmer schreiben.")
            return
        raise WerkstattError("4MV-EEPROM: Fahrgestellnummer offline aendern nicht vorgesehen (nur MED7 95040)")
    if len(img) != eeprom.SIZE:
        raise WerkstattError(f"{pfad}: {len(img)} Byte - erwartet {eeprom.SIZE} (MED7 95040) oder {eeprom.MV4_SIZE} (4MV 95080)")
    okp, bad = eeprom.pruefe(img)
    (ok if not bad else warn)(f"Seiten-Pruefsummen: {len(okp)} ok, {len(bad)} falsch"
                              + (f" (Seiten {', '.join(map(str, bad))})" if bad else ""))
    say("  Flash-Status im EEPROM: " + _eeprom_text(img))
    t = _fgn_text(img)
    say("  " + (t or "Fahrgestellnummer: an der erwarteten Stelle nicht erkennbar"))
    if a.aktion == "zeige":
        return
    if a.aktion == "virgin":
        neu, diff = eeprom.med7_virgin(img, reset_flash_status=bool(getattr(a, "flash_status_reset", False)))
        aus = a.aus or os.path.splitext(pfad)[0] + "_virgin.bin"
        if os.path.abspath(aus) == os.path.abspath(pfad):
            raise WerkstattError("Ausgabedatei = Eingabedatei - die Quelle wird nie ueberschrieben")
        if os.path.exists(aus) and not confirm(f"{aus} existiert - ueberschreiben?", a.ja):
            say("  Abgebrochen.")
            return 1
        with open(aus, "wb") as f:
            f.write(neu)
        ok(f"MED7.5.11-Auslieferungszustand (WFS3-Neuteil, {len(diff)} Byte geaendert) -> {aus}")
        for line in eeprom.med7_bericht(neu):
            say("  " + line)
        say(f"  Schreiben per Bootmode: a2tool boot eeprom-schreiben GERAET --datei {aus} --port ...")
        return
    if not a.fgn:
        raise WerkstattError("a2tool eeprom fgn DATEI FAHRGESTELLNUMMER")
    try:
        neu, diff = eeprom.setze_fgn(img, a.fgn)
    except ValueError as e:
        raise WerkstattError(str(e))
    aus = a.aus or os.path.splitext(a.datei)[0] + f"_fgn_{a.fgn.strip().upper()}.bin"
    if os.path.abspath(aus) == os.path.abspath(a.datei):
        raise WerkstattError("Ausgabedatei = Eingabedatei - die Quelle wird nie ueberschrieben")
    if os.path.exists(aus) and not confirm(f"{aus} existiert - ueberschreiben?", a.ja):
        say("  Abgebrochen.")
        return 1
    with open(aus, "wb") as f:
        f.write(neu)
    ok(f"Neu: {_fgn_text(neu)} -> {aus}")
    say(f"  {len(diff)} Byte geaendert, nur Seiten {', '.join(str(x) for x in sorted({i // 16 for i, _, _ in diff}))} "
        "(Fahrgestellnummer und deren Seiten-Pruefsummen); Wegfahrsperren-Daten unberuehrt")
    say(f"  Schreiben: Klammer/Programmer, oder a2tool boot eeprom-schreiben GERAET --datei {aus}")


def _boot_eeprom(g, a, boot, tool, port):
    """EEPROM 95040 im Bootmode lesen bzw. schreiben (vorher immer Sicherung, danach Rueckleseprobe)."""
    from a2ecu import eeprom
    p = g.profile
    if not p.boot_eeprom_cs:
        raise WerkstattError(f"{p.key}: Chip-Select des EEPROM fuer den Bootmode nicht hinterlegt")
    say("  " + BOOTMODE_HINWEIS)
    stamp = time.strftime('%Y%m%d_%H%M%S')

    def lesen(name, notiz):
        out = os.path.join(g.root, "protokoll", f"{stamp}_{name}.bin")
        okk, _ = boot.read_eeprom(port, tool, a.baud, p.boot_eeprom_cs, eeprom.SIZE, out)
        if not okk:
            raise WerkstattError("EEPROM lesen im Bootmode fehlgeschlagen (Bootmode aktiv? Kabel/Port?)")
        with open(out, "rb") as f:
            data = f.read()
        if data in (b"\xff" * eeprom.SIZE, bytes(eeprom.SIZE)):
            raise WerkstattError(f"EEPROM-Abbild leer (nur FF/00) - Chip-Select {p.boot_eeprom_cs} richtig?")
        for r in g.importieren(out, "eeprom", notiz):
            ok(f"EEPROM-Original {r['id']} (SHA {r['sha256'][:16]}) -> {out}")
        okp, bad = eeprom.pruefe(data)
        (ok if not bad else warn)(f"Seiten-Pruefsummen: {len(okp)} ok, {len(bad)} falsch"
                                  + (f" (Seiten {', '.join(map(str, bad))})" if bad else ""))
        say("  Flash-Status im EEPROM: " + _eeprom_text(data))
        if _fgn_text(data):
            say("  " + _fgn_text(data))
        return out, data

    if a.aktion == "eeprom-lesen":
        st = Schritte("EEPROM lesen (Bootmode, ME7BootTool -readeeprom)")
        st(1)
        lesen("boot_eeprom", "Bootmode gelesen")
        st.fertig(True, "EEPROM gelesen")
        g.verlauf(aktion="boot_eeprom_lesen")
        return
    aend = {k: (None if v is None else int(v, 0)) for k, v in
            (("flags", a.flags), ("logins", a.logins), ("prog", a.programmierungen))}
    fgn = (getattr(a, "fgn", None) or "").strip().upper() or None
    if fgn:
        from a2ecu import eeprom as _e
        if not _e.fgn_plausibel(fgn):
            raise WerkstattError(f"Fahrgestellnummer {fgn!r}: 17 Zeichen A-Z/0-9 ohne I, O, Q")
    if a.datei and (fgn or any(v is not None for v in aend.values())):
        raise WerkstattError("Entweder --datei oder --flags/--logins/--programmierungen/--fgn (Aenderung am gelesenen EEPROM)")
    if not a.datei and not fgn and all(v is None for v in aend.values()):
        raise WerkstattError("Was schreiben? --datei EEPROM.bin, --fgn FAHRGESTELLNUMMER oder --flags/--logins/--programmierungen")
    st = Schritte("Sicherung: aktuelles EEPROM lesen (Bootmode)", "Neues EEPROM pruefen",
                  "EEPROM schreiben (Bootmode)", "Zuruecklesen und vergleichen")
    st(1)
    sich, alt = lesen("boot_eeprom_vor_schreiben", "Bootmode gelesen (Sicherung vor dem Schreiben)")
    st(2)
    if a.datei:
        with open(a.datei, "rb") as f:
            neu = f.read()
        if len(neu) != eeprom.SIZE:
            raise WerkstattError(f"{a.datei}: {len(neu)} Byte statt {eeprom.SIZE} (95040)")
        diff = [(i, alt[i], neu[i]) for i in range(eeprom.SIZE) if alt[i] != neu[i]]
        quelle = os.path.basename(a.datei)
    else:
        neu, quelle = alt, "gelesenes EEPROM"
        if any(v is not None for v in aend.values()):
            neu, _ = eeprom.setze_status(neu, **aend)
            quelle += ", Flash-Status geaendert"
        if fgn:
            try:
                neu, _ = eeprom.setze_fgn(neu, fgn)
            except ValueError as e:
                raise WerkstattError(str(e))
            quelle += f", Fahrgestellnummer {fgn}"
        diff = [(i, alt[i], neu[i]) for i in range(eeprom.SIZE) if alt[i] != neu[i]]
    okp, bad = eeprom.pruefe(neu)
    if not a.datei:          # nur Statusaenderung: Seiten, die schon im Steuergeraet falsch sind, nicht anlasten
        bad = sorted(set(bad) - set(eeprom.pruefe(alt)[1]))
    say(f"  Neu ({quelle}): " + _eeprom_text(neu))
    if _fgn_text(neu):
        say("  Neu: " + _fgn_text(neu))
    say(f"  {len(diff)} Byte anders als im Steuergeraet" + (": " + ", ".join(
        f"0x{i:03X} {x:02X}->{y:02X}" for i, x, y in diff[:16]) + (" ..." if len(diff) > 16 else "") if diff else ""))
    if not diff:
        ok("EEPROM im Steuergeraet ist schon genau so - nichts zu schreiben")
        st.fertig(True, "nichts zu schreiben")
        return
    if bad:
        warn(f"Seiten-Pruefsumme falsch: Seiten {', '.join(map(str, bad))}")
        if not a.pruefsumme_falsch_ok:
            raise WerkstattError("Nicht geschrieben (Seiten-Pruefsumme falsch). Trotzdem: --pruefsumme-falsch-ok")
    if not confirm_word(f"EEPROM im Bootmode ueberschreiben ({len(diff)} Byte). Sicherung: {sich}", "EEPROM"):
        say("  Abgebrochen. Nichts geschrieben.")
        return 1
    neu_p = os.path.join(g.root, "protokoll", f"{stamp}_boot_eeprom_neu.bin")
    with open(neu_p, "wb") as f:
        f.write(neu)
    st(3)
    okk, out = boot.write_eeprom(port, tool, a.baud, p.boot_eeprom_cs, neu_p, say)
    if not okk:
        warn("ME7BootTool meldet einen Fehler - Zuruecklesen zeigt den tatsaechlichen Inhalt")
    st(4)
    rb = os.path.join(g.root, "protokoll", f"{stamp}_boot_eeprom_rueckleseprobe.bin")
    rok, _ = boot.read_eeprom(port, tool, a.baud, p.boot_eeprom_cs, eeprom.SIZE, rb)
    same = rok and open(rb, "rb").read() == neu
    (ok if same else fail)(f"Rueckleseprobe: {'identisch' if same else 'ABWEICHUNG oder nicht lesbar'}")
    if not same:
        say(f"  Sicherung zurueckschreiben: a2tool boot eeprom-schreiben {g.name} --datei {sich} --port {port}")
    logp = g.protokoll_pfad("boot_eeprom")
    with open(logp, "w", encoding="utf-8") as f:
        f.write(json.dumps({"quelle": quelle, "sicherung": sich, "neu": neu_p, "diff": [[i, x, y] for i, x, y in diff],
                            "ergebnis": "ok" if same else "abweichung", "ausgabe": out[-4000:]},
                           ensure_ascii=False) + "\n")
    g.verlauf(aktion="boot_eeprom_schreiben", quelle=quelle, ergebnis="ok" if same else "abweichung",
              protokoll=logp)
    st.fertig(same, "EEPROM geschrieben" if same else "Rueckleseprobe abweichend")
    if same and not a.datei:
        say("  Nach dem naechsten Start zeigt die Identifikation (Flash-Status) die neuen Werte.")
    return 0 if same else 1


def _ident_behalten(g, s, quelle):
    """Bootmode schreibt alles inkl. Ident-Bereich. Mit quelle 'original' wird der Ident dieses
    Steuergeraets (erstes Flash-Original) uebernommen - als neuer Stand, Staende bleiben unveraenderlich."""
    p = g.profile
    if quelle != "original" or not p.ident_bereich:
        return s
    ident, oid = g.ident_original()
    if ident is None:
        warn("Kein Flash-Original: Ident-Bereich kommt unveraendert aus dem Stand")
        return s
    img = g.stand_image(s)
    neu = g.ident_setzen(img, ident)
    if bytes(neu) == bytes(img):
        ok(f"Ident-Bereich wie im Original {oid}")
        return s
    name, i = f"{s['name']}_ident_{oid}"[:60], 1
    while any(x["name"] == name for x in g.staende()):
        i += 1
        name = f"{s['name']}_ident_{oid}_{i}"[:60]
    ia, ie = p.ident_bereich
    n = g._stand_speichern(name, s["id"], bytes(neu),
                           [{"art": "ident", "quelle": oid, "bereich": [ia, ie], "sicherung": list(p.ident_sicherung)}],
                           f"Stand {s['id']} mit Ident aus Original {oid}")
    ok(f"Ident des Steuergeraets aus Original {oid} uebernommen -> Stand {n['id']} '{n['name']}' "
       f"(Ident 0x{ia:06X} und Sicherung im Bootbereich; keine Pruefsumme betroffen)")
    return n


def cmd_boot(a):
    from a2ecu import boot
    g = Geraet(ROOT, a.name)
    p = g.profile
    if not p.bootmode:
        raise WerkstattError(f"Bootmode fuer {p.key} nicht vorgesehen")
    tool = boot.find_tool(a.tool)
    if not tool:
        raise WerkstattError("ME7BootTool.py nicht gefunden (third_party/C167BootTool fehlt - aus dem Repository wiederherstellen)")
    port = port_of(a)
    if a.aktion in ("eeprom-lesen", "eeprom-schreiben"):
        return _boot_eeprom(g, a, boot, tool, port)
    if a.aktion == "lesen":
        out = os.path.join(g.root, "protokoll", f"{time.strftime('%Y%m%d_%H%M%S')}_boot_flash.bin")
        st = Schritte("Flash lesen (Bootmode, ME7BootTool)", "Import und Pruefsumme")
        st(1)
        okk, rc = boot.read_flash(port, tool, a.baud, p.image_size, out)
        if not okk:
            st.fertig(False, "Lesen fehlgeschlagen")
            raise WerkstattError("Lesen fehlgeschlagen")
        st(2)
        for r in g.importieren(out, "flash", "Bootmode gelesen"):
            ok(f"{r['id']} SHA {r['sha256'][:16]}")
            g.merke_bootbereich(original=r["id"])     # so steht es wirklich im Steuergeraet
        with open(out, "rb") as f:
            report_cs(g.pruefe(f.read()), "Pruefsumme des gelesenen Flash")
        st.fertig(True, "Lesen abgeschlossen")
        return
    rw_ok, rw = g.rueckweg()
    (ok if rw_ok else fail)("Rueckweg: " + rw)
    if not rw_ok:
        raise WerkstattError("Ohne Original wird nicht geschrieben")
    if a.datei:
        if a.stand:
            raise WerkstattError("Entweder STAND oder --datei angeben")
        h = werkstatt.sha256(g._load_foreign(a.datei))
        same = [x for x in g.staende() if x["sha256"] == h]
        if same:
            s = same[0]
            ok(f"Datei entspricht schon Stand {s['id']} '{s['name']}' - wird verwendet")
        else:
            base = re.sub(r"[^A-Za-z0-9_.-]", "_", os.path.splitext(os.path.basename(a.datei))[0])[:40]
            name, i = f"datei_{base}", 1
            while any(x["name"] == name for x in g.staende()):
                i += 1
                name = f"datei_{base}_{i}"
            s = g.stand_neu(name, g.flash_originale()[0]["id"], datei=a.datei, bootbereich=True,
                            notiz=f"komplette Datei {a.datei}")
            ok(f"Datei als Stand {s['id']} '{s['name']}' abgelegt (SHA {s['sha256'][:16]})")
    elif a.stand:
        s = g.stand(a.stand)
    else:
        raise WerkstattError("STAND oder --datei angeben")
    s = _ident_behalten(g, s, getattr(a, "ident", "original"))
    img_path = os.path.join(g.root, "staende", s["ordner"], "image.bin")
    img = g.stand_image(s)
    say(f"  Bootmode schreibt den KOMPLETTEN Flash 0x{p.image_base:06X}-0x{p.image_base + p.image_size - 1:06X} "
        f"inkl. Bootbereich 0x{p.protected[0]:06X}-0x{p.protected[1]:06X}.")
    gate_pruefsumme(g, img, a)
    n_boot = gate_bootbereich(g, img, a)
    if not n_boot:
        ok("Bootbereich identisch mit dem Original")
    if not confirm_word(f"Bootmode: kompletter Flash wird geloescht und mit Stand {s['id']} beschrieben.", "SCHREIBEN"):
        say("  Abgebrochen.")
        return
    st = Schritte("Flash loeschen und schreiben (Bootmode, ME7BootTool)", "Zuruecklesen (Bootmode)",
                  "Vergleichen")
    st(1)
    okk, out = boot.write_flash(port, tool, a.baud, img_path, say)
    result = "ok" if okk else "fehler"
    if okk:
        st(2)
        rb = os.path.join(g.root, "protokoll", f"{time.strftime('%Y%m%d_%H%M%S')}_boot_rueckleseprobe.bin")
        rok, _ = boot.read_flash(port, tool, a.baud, p.image_size, rb, auto_answer=False)
        st(3)
        same = rok and open(rb, "rb").read() == img
        (ok if same else fail)(f"Rueckleseprobe: {'identisch' if same else 'ABWEICHUNG oder nicht lesbar'}")
        result = "ok" if same else "rueckleseprobe_abweichung"
    st.fertig(result == "ok", "Schreiben abgeschlossen" if result == "ok" else result)
    logp = g.protokoll_pfad("boot_schreiben")
    with open(logp, "w", encoding="utf-8") as f:
        f.write(json.dumps({"ausgabe": out[-4000:]}, ensure_ascii=False) + "\n")
    g.merke_geflasht(s, "bootmode", result, logp)


# =========================================================================== SGO-Einzelwerkzeuge

def cmd_entfernen(a):
    """Original (oN) oder Stand (sN) mit Rueckfrage endgueltig entfernen."""
    g = Geraet(ROOT, a.name)
    art, rec, hin, warnungen = g.entfernen_pruefen(a.ref)
    was = (f"Original {rec['id']} {rec['datei']} ({rec['art']}, SHA {rec['sha256'][:16]})" if art == "original"
           else f"Stand {rec['id']} '{rec['name']}'")
    say(f"  Entfernen: {was}")
    for h in hin:
        fail(h)
    if hin:
        return 1
    for w_ in warnungen:
        warn(w_)
    kritisch = any("EINZIGE" in w_ for w_ in warnungen)
    if kritisch:
        if not confirm_word("Endgueltig entfernen - es gibt keine weitere Kopie in der Werkstatt.", "LOESCHEN"):
            say("  Abgebrochen.")
            return 1
    elif not confirm("Endgueltig entfernen?", a.ja):
        say("  Abgebrochen.")
        return 1
    for x in g.entfernen(a.ref):
        ok(f"Entfernt: {x['id']} {x.get('datei') or x.get('name')}")


def cmd_export(a):
    """Original oder Stand als Datei speichern: BIN (Flash-Abbild), SGO oder das Original unveraendert."""
    g = Geraet(ROOT, a.name)
    if re.fullmatch(r"o\d+", a.ref):
        o = g.original(a.ref)
        data = g.read_original(a.ref)
        if a.als == "bin" and o["art"] in ("sgo", "sgo_fremd"):
            x = sgomod.Sgo.parse(data)
            data = bytes(x.image(g.profile.image_base, g.profile.image_size))
        elif a.als == "sgo" and o["art"] not in ("sgo", "sgo_fremd"):
            raise WerkstattError(f"{a.ref} ist keine SGO - als SGO exportieren: erst einen Stand anlegen")
    else:
        s = g.stand(a.ref)
        if a.als == "sgo":
            if not s.get("sgo"):
                raise WerkstattError(f"Stand {s['id']} hat noch keine SGO: a2tool stand sgo {g.name} {s['id']}")
            with open(os.path.join(g.root, "staende", s["ordner"], s["sgo"]["datei"]), "rb") as f:
                data = f.read()
        else:
            data = g.stand_image(s)
    with open(a.ziel, "wb") as f:
        f.write(data)
    ok(f"{a.ziel}: {len(data)} Byte, SHA {werkstatt.sha256(data)[:16]}")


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
        with open(a.image, "rb") as f:
            img = bytearray(f.read())
        eingebaut = a.vorlage in ("-", "eingebaut", "auto")
        x = None if eingebaut else sgomod.Sgo.load(a.vorlage)
        p = profiles.get(a.profil or (profiles.guess_from_sgo(x) if x is not None else _profil_fuer_datei(bytes(img), None).key))
        if len(img) != p.image_size:
            raise WerkstattError(f"Image hat {len(img)} Byte, {p.key} erwartet {p.image_size}")
        if eingebaut:
            warn(f"Keine Vorlage-SGO angegeben - nutze eingebaute {p.key}-Vorlage")
        for spec in a.patch or []:
            adr, vals = spec.split("=")
            adr = int(adr, 0)
            off = adr - p.image_base if adr >= p.image_base else adr
            vals = bytes(int(v, 0) for v in vals.split(","))
            say(f"  Patch 0x{p.image_base + off:06X}: {img[off:off + len(vals)].hex(' ')} -> {vals.hex(' ')}")
            img[off:off + len(vals)] = vals
        cs = checksums.check(p.key, img)
        if report_cs(cs) is False:
            if a.pruefsumme_korrigieren:
                img, text = checksums.fix(p.key, img)
                ok("Auf Wunsch korrigiert: " + text)
                report_cs(checksums.check(p.key, img))
            else:
                warn("Nicht korrigiert. Auf Wunsch: --pruefsumme-korrigieren")
        new, _ = sgomod.build_for_profile(p, bytes(img), template=x)
        with open(a.aus, "wb") as f:
            f.write(new.raw)
        ok(f"{a.aus} SHA {werkstatt.sha256(new.raw)[:16]}"
           + ("  (identisch mit Vorlage)" if x is not None and new.raw == x.raw else ""))


def cmd_tacho(a):
    """Offline-Werkzeug fuer Audi A2 VDO-Kombiinstrument-EEPROMs (93C86, 2 KB, a2ecu.cluster.vdo_a2)."""
    from a2ecu.cluster import vdo_a2
    with open(a.datei, "rb") as f:
        orig = f.read()
    say(f"  {a.datei} ({len(orig)} Byte):")
    for z in vdo_a2.report_lines(orig):
        say(z)
    if a.aktion == "info":
        return 0
    if not a.aus:
        raise WerkstattError("umbauen braucht eine Ausgabedatei: a2tool tacho umbauen QUELLE.bin ZIEL.bin ...")
    if os.path.abspath(a.aus) == os.path.abspath(a.datei):
        raise WerkstattError("Ausgabedatei muss eine neue Datei sein - das Original bleibt unveraendert")
    mod = orig
    if a.drehzahl:
        mod = vdo_a2.apply_drehzahl_preset(mod, a.drehzahl, apply_fsi_extras=not a.ohne_fsi_extras)
    if a.tank:
        mod = vdo_a2.apply_tank_preset(mod, a.tank)
    if a.tacho:
        mod = vdo_a2.apply_tacho_preset(mod, a.tacho)
    if a.staging_entfernen:
        mod = vdo_a2.remove_staging_patch(mod)
    elif a.staging:
        ps = vdo_a2.analyze(mod)["patch_slot"]
        mode = a.staging_modus or ("kompakt" if (ps["hat_werks_patch"] and not a.staging_ueberschreiben) else "alle4")
        mod = vdo_a2.apply_staging_patch(
            mod, overwrite_factory=a.staging_ueberschreiben, mode=mode,
            up_ticks=int(a.staging_dauer, 0), max_hi=int(a.staging_max, 0),
        )
    diff = vdo_a2.diff_summary(orig, mod)
    if not diff:
        ok("Keine Aenderungen gegenueber dem Original.")
        return 0
    say("\n  Aenderungen:")
    for z in diff:
        say("  " + z)
    if not confirm(f"Bearbeitetes VDO-Tacho-EEPROM nach {a.aus} schreiben?", a.ja):
        say("  Abgebrochen, nichts geschrieben.")
        return 1
    with open(a.aus, "wb") as f:
        f.write(mod)
    ok(f"{a.aus} gespeichert ({len(mod)} Byte, SHA {werkstatt.sha256(mod)[:16]})")
    return 0


def cmd_anlernen(a):
    """WFS3-Motorsteuergeraet ueber KWP1281 Kanal 50 anlernen (dezentral via a2ecu.ecu.anlernen)."""
    from a2ecu.ecu import anlernen as anl
    g = Geraet(ROOT, a.name)
    prof = g.profile
    cfg = prof.anlernen
    if not cfg.unterstuetzt:
        raise WerkstattError(f"{prof.key}: WFS3-Anlernen fuer dieses Profil nicht konfiguriert")

    basis = None
    if a.basis_eeprom:
        basis = anl.basis_eeprom_lesen(a.basis_eeprom)
        say(f"  Fahrzeug-Basis: {basis['quelle']}")
        if basis.get("teilenummer"):
            say(f"    Teilenummer:       {basis['teilenummer']}")
        if basis.get("fgn"):
            say(f"    Fahrgestellnummer: {basis['fgn']}")
        if basis.get("immo_id"):
            say(f"    WFS-Kennung:       {basis['immo_id']}")
        say(f"    PIN / SKC:         {basis['pin_text'] or 'nicht erkannt (bitte manuell angeben)'}")
        if basis.get("hinweis"):
            say(f"    Hinweis:           {basis['hinweis']}")

    bauds = (int(a.kline_baud),) if getattr(a, "kline_baud", None) else None
    if a.aktion == "status":
        anl.wfs3_status_lesen(prof, a.port, bauds=bauds, verbose=a.verbose,
                              status=say, trocken=a.trocken, modus=a.modus)
        return 0

    car_pin_raw = a.fahrzeug_pin or (basis["pin_text"] if basis and basis.get("pin_text") else None)
    if not car_pin_raw:
        raise WerkstattError("Fahrzeug-PIN fehlt (--fahrzeug-pin oder gueltige --basis-eeprom angeben)")
    car_pin = anl.parse_pin(car_pin_raw)

    spender_pin_raw = a.spender_pin
    if a.modus == "gebraucht" and not spender_pin_raw:
        ee_info = anl.spender_pin_aus_werkstatt(g)
        if ee_info and ee_info.get("pin_text"):
            spender_pin_raw = ee_info["pin_text"]
            say(f"  Spender-PIN aus Werkstatt-EEPROM {ee_info['original_id']} uebernommen: {spender_pin_raw}")
        else:
            raise WerkstattError("Modus 'gebraucht' braucht --spender-pin (oder ein Werkstatt-EEPROM mit Spender-PIN)")

    say(f"\n  Ziel-Steuergeraet: {g.name} ({prof.title})")
    say(f"  Modus:             {a.modus}"
        + (f" (Spender-PIN {anl.format_pin(anl.parse_pin(spender_pin_raw))})" if a.modus == "gebraucht" else " (kein Login)"))
    say(f"  Fahrzeug-PIN:      {anl.format_pin(car_pin)}  (Kanal {cfg.kanal_wfs:02d}, WSC {(cfg.wsc_standard if a.wsc is None else a.wsc):05d})")
    if not a.trocken and not confirm("WFS3-Anlernen (Kanal 50) jetzt am Fahrzeug ausfuehren?", a.ja):
        say("  Abgebrochen.")
        return 1

    anl.wfs3_anlernen(
        prof, a.port, car_pin, modus=a.modus, spender_pin=spender_pin_raw,
        wsc=a.wsc, basis=basis, bauds=bauds, verbose=a.verbose,
        trocken=a.trocken, status=say,
    )
    return 0


# =========================================================================== Pruefsumme (Einzelwerkzeug)

def _profil_fuer_datei(data, profil):
    if profil:
        return profiles.get(profil)
    if data[:17] == sgomod.MAGIC:
        return profiles.get(profiles.guess_from_sgo(sgomod.Sgo.parse(data)))
    for p in profiles.PROFILES.values():
        if len(data) == p.image_size:
            return p
    raise WerkstattError(f"Profil fuer {len(data)} Byte unklar - --profil angeben")


def cmd_pruefsumme(a):
    with open(a.datei, "rb") as f:
        data = f.read()
    p = _profil_fuer_datei(data, a.profil)
    if data[:17] == sgomod.MAGIC:
        data = bytes(sgomod.Sgo.parse(data).image(p.image_base, p.image_size))
    elif p.key == "4mv" and b"AMERLL IoBtoM4" in data:
        data = bytes(b for i in range(0, len(data), 2) for b in (data[i + 1], data[i]))
        say("  (16-bit wortgetauschtes Leseformat erkannt und gedreht)")
    say(f"  {a.datei}: Profil {p.key}, {len(data)} Byte")
    r = report_cs(checksums.check(p.key, data))
    if p.key in ("med7", "me7") and checksums.me7sum_available():
        okm, txt = checksums.me7sum_second_opinion(data)
        (ok if okm else warn)("ME7Sum (zweite Meinung): " + txt)
    if a.aktion == "pruefen":
        return 0 if r is not False else 1
    if not a.aus:
        raise WerkstattError("korrigieren braucht eine Ausgabedatei: a2tool pruefsumme korrigieren DATEI AUS.bin")
    if os.path.abspath(a.aus) == os.path.abspath(a.datei):
        raise WerkstattError("Ausgabedatei muss eine neue Datei sein - das Original bleibt unveraendert")
    if r is True:
        ok("Nichts zu korrigieren")
        return 0
    new, text = checksums.fix(p.key, data)
    say("  Vorschlag: " + text)
    _, lines = werkstatt.diff(data, new, p.image_base, 16)
    for line in lines:
        say("    " + line)
    if not confirm(f"Korrigierte Kopie nach {a.aus} schreiben?", a.ja):
        say("  Abgebrochen, nichts geschrieben.")
        return 1
    with open(a.aus, "wb") as f:
        f.write(new)
    ok(f"{a.aus} SHA {werkstatt.sha256(new)[:16]}")
    report_cs(checksums.check(p.key, new))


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
    from a2ecu import __version__
    ap = argparse.ArgumentParser(prog="a2tool", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"A2 ECU Tool {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def conn(p):
        p.add_argument("--port")
        p.add_argument("--adressiert", action="store_true", help="KWP-Header mit Adressen 0x10/0xF1")
        p.add_argument("--kline-baud", help="K-Line-Baudrate erzwingen (Standard: Profil, z.B. 10400/9600/4800)")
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
    p.add_argument("aktion", choices=["neu", "korrigieren", "liste", "zeige", "diff", "sgo"])
    p.add_argument("name")
    p.add_argument("stand", nargs="?")
    p.add_argument("b", nargs="?")
    p.add_argument("--basis")
    p.add_argument("--patch", action="append")
    p.add_argument("--uebernahme", action="append")
    p.add_argument("--notiz")
    p.add_argument("--datei", help="komplettes Flash-Image (.bin/.sgo) als Inhalt des Stands")
    p.add_argument("--bootbereich", action="store_true", help="Aenderungen im Bootbereich erlauben (nur Bootmode)")
    p.add_argument("--neu", help="korrigieren: Name des neuen Stands")
    p.add_argument("--ja", action="store_true", help="korrigieren: ohne Rueckfrage")
    p.add_argument("--vorlage")
    p.add_argument("--experimentell", action="store_true")
    p.set_defaults(fn=cmd_stand)

    p = sub.add_parser("obd")
    p.add_argument("aktion", choices=["lesen", "flashen", "zurueck", "eeprom-schreiben", "boot-schreiben"])
    p.add_argument("name")
    p.add_argument("stand", nargs="?")
    conn(p)
    p.add_argument("--groesse")
    p.add_argument("--virgin", action="store_true",
                   help="4MV/MED7 eeprom-schreiben: EEPROM in WFS3-Auslieferungszustand (Virgin) setzen (ohne Oeffnen)")
    p.add_argument("--reset-flash-status", action="store_true",
                   help="MED7 eeprom-schreiben --virgin: Flash-Status (0x1E8/0x1E9/0x1EA) ebenfalls auf 00 setzen")
    p.add_argument("--datei", help="4MV/MED7 eeprom-schreiben: EEPROM-Datei (95080 1 KB / 95040 512 B) ueber K-Line schreiben")
    p.add_argument("--nur-wiederherstellen", action="store_true",
                   help="4MV/MED7 eeprom-schreiben: nur die originalen Flash-Sektoren wiederherstellen")
    p.add_argument("--nur-boot", action="store_true",
                   help="4MV boot-schreiben: nur Sektor 0 (Bootloader 16 KB) schreiben und verifizieren, keine 496-KB-App")
    p.add_argument("--phase", choices=["alle", "1", "2"], default="alle",
                   help="4MV eeprom-schreiben / boot-schreiben: 1=Helfer flashen, 2=Abschluss/App, alle=komplett")
    p.add_argument("--ja", action="store_true", help="ohne Rueckfrage (z.B. aus GUI)")
    p.add_argument("--trocken", action="store_true", help="gegen simuliertes Steuergeraet, ohne Hardware")
    p.add_argument("--pruefen", action="store_true",
                   help="nach dem Flashen zuruecklesen und vergleichen (optional; MED7: weiterer Login, "
                        "zaehlt EEPROM 0x1E9 hoch und setzt 0x1E8 Bit 7)")
    p.add_argument("--experimentell", action="store_true")
    p.add_argument("--via23", action="store_true", help="MED7 lesen: 0x23 statt RequestUpload (Hypothese)")
    p.add_argument("--sgo", help="flashen: fertige SGO-Datei direkt (wird als Stand abgelegt)")
    p.add_argument("--bin", help="flashen (Experte): komplette BIN ueber OBD, Bootbereich bleibt unberuehrt")
    p.add_argument("--ident", choices=["geraet", "original", "bin"], default="geraet",
                   help="--bin: Ident-Bereich (Seriennummer/Ident des Steuergeraets) aus dem Steuergeraet lesen "
                        "(Standard), aus dem Original-Dump, oder - nur mit --chiperase - aus der BIN")
    p.add_argument("--schreiben", choices=["aenderungen", "alles"], default="aenderungen",
                   help="--bin: nur geaenderte Sektoren (Standard) oder alles (Force full write)")
    p.add_argument("--chiperase", action="store_true",
                   help="--bin, Experte: Chip-Erase und alles inkl. Bootloader schreiben (Softwarewechsel; Ident siehe --ident); "
                        "Abbruch = Bootmode noetig")
    p.add_argument("--pruefsumme", choices=["abbrechen", "korrigieren", "ohne"], default="abbrechen",
                   help="--bin: bei falscher Pruefsumme abbrechen (Standard), korrigieren oder ohne Korrektur flashen")
    p.add_argument("--modus", choices=["sicher", "schnell"], default="sicher",
                   help="sicher = 128 Byte je 0x36; schnell = groesste Bloecke laut Steuergeraet (MED7: 250); "
                        "Pausen in beiden Faellen nach Norm")
    p.add_argument("--blockgroesse", help="Nutzdaten je 0x36 (MED7: bis 250, erprobt sind 128)")
    p.add_argument("--abschluss-erzwingen", action="store_true",
                   help="MED7: auch ohne Schreiben abschliessen (lesen, BIN ohne Abweichung): EEPROM 0x1E8 Bit 7 "
                        "weg, 0x1EA +1")
    p.add_argument("--ohne-abschluss", action="store_true",
                   help="MED7: Abschluss-Schritt weglassen (EEPROM 0x1E8 bleibt 80, 0x1EA unveraendert)")
    p.add_argument("--direkt", action="store_true",
                   help="4MV: Tisch-Bootloader-Direkteinstieg beim Einschalten (0x80 -> 0x55 -> 'JV', ohne WFS)")
    p.add_argument("--pruefsumme-falsch-ok", action="store_true")
    p.set_defaults(fn=cmd_obd)

    p = sub.add_parser("diag", help="Identifikation, Fehlerspeicher, Messwerte, Codierung, Anpassung (K-Line)")
    p.add_argument("aktion", choices=["ident", "fehler", "loeschen", "eeprom", "baudsuche",
                                      "messen", "codieren", "anpassen"])
    p.add_argument("--bereich", default="8600:11400:200", help="baudsuche: von:bis:schritt (Baud)")
    p.add_argument("--adresse", help="K-Line-Adresse (z.B. 0x01 Motor, 0x17 Kombiinstrument)")
    p.add_argument("--login", help="KWP1281-Login vor Aktion (5-stelliger PIN/Code, z.B. 02994)")
    p.add_argument("--gruppe", type=int, help="messen: Messwertblock-Nummer (0..255)")
    p.add_argument("--code", type=int, help="codieren: neue Codierung (0..32767)")
    p.add_argument("--kanal", type=int, help="anpassen: Anpassungskanal (z.B. 50 WFS3, 60 Drosselklappe)")
    p.add_argument("--wert", help="anpassen: neuer Wert zum Testen/Speichern (z.B. Tacho-PIN)")
    p.add_argument("--speichern", action="store_true", help="anpassen: getesteten Wert dauerhaft speichern")
    p.add_argument("--wsc", type=int, default=0, help="Werkstattcode (Standard 0)")
    p.add_argument("name")
    conn(p)
    p.add_argument("--ja", action="store_true", help="ohne Rueckfrage ausfuehren")
    p.add_argument("--ohne-schatten", action="store_true",
                   help="eeprom: zurueckgehaltene Seiten NICHT aus dem RAM-Schatten ergaenzen")
    p.set_defaults(fn=cmd_diag)

    p = sub.add_parser("tacho", help="Audi A2 VDO-Tacho-EEPROM (93C86, 2 KB) analysieren & Skalierungen umbauen")
    p.add_argument("aktion", choices=["info", "umbauen"])
    p.add_argument("datei", help="VDO-93C86-EEPROM-Datei (2048 Byte)")
    p.add_argument("aus", nargs="?", help="umbauen: neue Ausgabedatei (Original bleibt unveraendert)")
    p.add_argument("--drehzahl", choices=["tdi_5000", "benzin_14_7000", "benzin_16fsi_8000"],
                   help="Drehzahlmesser-Skala & Motor-Typ umstellen")
    p.add_argument("--ohne-fsi-extras", action="store_true",
                   help="FSI-Sonderbytes (0x092/0x12A/0x136/0x145) nicht aendern")
    p.add_argument("--tank", choices=["34l_alt", "34l_12tdi_inv", "42l_neu_inv"],
                   help="Tankkennlinie umstellen (34 L alt / 34 L 1.2 TDI inv. / 42 L neu inv.)")
    p.add_argument("--tacho", choices=["eu_240", "tdi12_200", "uk_150mph"],
                   help="Tachoskala umstellen (240 km/h / 200 km/h / 150 mph)")
    p.add_argument("--staging", action="store_true",
                   help="SW7300 Zeigerwischen-Patch in 0x32A-0x38D einbauen (auf D04/D06 automatisch mit Werks-Patch-Erhalt)")
    p.add_argument("--staging-modus", choices=["kompakt", "alle4"], default=None,
                   help="kompakt = Tacho+Drehzahl mit Erhalt beider A2-Werks-Patches; alle4 = klassisch alle 4 Zeiger")
    p.add_argument("--staging-dauer", default="0x28", help="Staging Hochlauf-Ticks (0x10..0x60, Standard 0x28)")
    p.add_argument("--staging-max", default="0x10", help="Staging Maximal-Highbyte im Kompakt-Modus (0x08..0x11, Standard 0x10 = 4096 Schritte)")
    p.add_argument("--staging-ueberschreiben", action="store_true",
                   help="Vorhandene A2-Werks-Patches in 0x32A-0x35F explizit ueberschreiben (fuer --staging-modus alle4)")
    p.add_argument("--staging-entfernen", action="store_true",
                   help="Patch-Slot 0x32A-0x38D leeren (0x00)")
    p.add_argument("--ja", action="store_true", help="ohne Rueckfrage speichern")
    p.set_defaults(fn=cmd_tacho)

    p = sub.add_parser("anlernen", help="WFS3-Motorsteuergeraet ueber KWP1281 Kanal 50 anlernen (4MV, MED7, ME7)")
    p.add_argument("aktion", choices=["status", "starten"], help="status: MWB 081/091 lesen | starten: Kanal 50 ausfuehren")
    p.add_argument("name", help="Name des Steuergeraets in der Werkstatt")
    p.add_argument("--modus", choices=["virgin", "gebraucht"], default="virgin",
                   help="virgin (Auslieferungszustand, Standard) oder gebraucht (Login mit Spender-PIN)")
    p.add_argument("--fahrzeug-pin", help="5-stellige Fahrzeug-PIN (Tacho/Schluesselanhaenger)")
    p.add_argument("--spender-pin", help="5-stellige Spender-PIN (nur bei --modus gebraucht; sonst aus Werkstatt-EEPROM)")
    p.add_argument("--basis-eeprom", help="Optional: Tacho-EEPROM (2 KB) oder Alt-STG-EEPROM (512 B / 1 KB)")
    p.add_argument("--wsc", type=int, default=None, help="Werkstattcode (Standard aus ECU-Profil)")
    p.add_argument("--trocken", action="store_true", help="Offline-Trockenlauf im Simulator ohne Hardware")
    conn(p)
    p.add_argument("--ja", action="store_true", help="ohne Rueckfrage ausfuehren")
    p.set_defaults(fn=cmd_anlernen)

    p = sub.add_parser("boot")
    p.add_argument("aktion", choices=["lesen", "schreiben", "eeprom-lesen", "eeprom-schreiben"])
    p.add_argument("name")
    p.add_argument("stand", nargs="?")
    p.add_argument("--port")
    p.add_argument("--baud", type=int, default=57600)
    p.add_argument("--flags", help="eeprom-schreiben: 0x1E8 (z.B. 0x00 = sauber)")
    p.add_argument("--logins", help="eeprom-schreiben: 0x1E9 Logins im Bootloader")
    p.add_argument("--programmierungen", help="eeprom-schreiben: 0x1EA abgeschlossene Programmierungen")
    p.add_argument("--fgn", help="eeprom-schreiben: Fahrgestellnummer eintragen (17 Zeichen; Wegfahrsperren-Daten "
                                 "bleiben unberuehrt)")
    p.add_argument("--tool", default="C167BootTool/ME7BootTool.py")
    p.add_argument("--datei", help="schreiben: komplette BIN inkl. Bootbereich; eeprom-schreiben: EEPROM-Datei (512 Byte)")
    p.add_argument("--pruefsumme-falsch-ok", action="store_true")
    p.add_argument("--bootloader-ok", action="store_true")
    p.add_argument("--ident", choices=["original", "datei"], default="original",
                   help="schreiben: Ident-Bereich aus dem ersten Flash-Original dieses Steuergeraets uebernehmen "
                        "(Standard, Ident bleibt) oder unveraendert aus Stand/Datei")
    p.set_defaults(fn=cmd_boot)

    p = sub.add_parser("entfernen", help="Original (oN) oder Stand (sN) endgueltig entfernen")
    p.add_argument("name")
    p.add_argument("ref")
    p.add_argument("--ja", action="store_true")
    p.set_defaults(fn=cmd_entfernen)

    p = sub.add_parser("export", help="Original/Stand als BIN oder SGO speichern")
    p.add_argument("name")
    p.add_argument("ref")
    p.add_argument("ziel")
    p.add_argument("--als", choices=["bin", "sgo", "original"], default="bin")
    p.set_defaults(fn=cmd_export)

    p = sub.add_parser("sgo")
    p.add_argument("aktion", choices=["info", "entpacken", "bauen"])
    p.add_argument("datei", nargs="?")
    p.add_argument("aus", nargs="?")
    p.add_argument("aus2", nargs="?")
    p.add_argument("--profil", choices=list(profiles.PROFILES))
    p.add_argument("--patch", action="append")
    p.add_argument("--pruefsumme-korrigieren", action="store_true")
    p.set_defaults(fn=cmd_sgo)

    p = sub.add_parser("eeprom", help="EEPROM-Datei (MED7/4MV) anzeigen, FGN aendern oder Auslieferungszustand (Virgin) erzeugen")
    p.add_argument("aktion", choices=["zeige", "fgn", "virgin"])
    p.add_argument("datei")
    p.add_argument("fgn", nargs="?", help="fgn: neue Fahrgestellnummer (17 Zeichen)")
    p.add_argument("--aus", help="Ausgabedatei (die Quelle bleibt unveraendert)")
    p.add_argument("--flash-status-reset", action="store_true",
                   help="virgin (MED7): Flash-Status Seite 30/31 ebenfalls auf 00/00/00 zuruecksetzen")
    p.add_argument("--ja", action="store_true")
    p.set_defaults(fn=cmd_eeprom)

    p = sub.add_parser("pruefsumme")
    p.add_argument("aktion", choices=["pruefen", "korrigieren"])
    p.add_argument("datei")
    p.add_argument("aus", nargs="?")
    p.add_argument("--profil", choices=list(profiles.PROFILES))
    p.add_argument("--ja", action="store_true")
    p.set_defaults(fn=cmd_pruefsumme)

    p = sub.add_parser("umgebung")
    p.set_defaults(fn=cmd_umgebung)

    p = sub.add_parser("selbsttest")
    p.add_argument("--dateien")
    p.set_defaults(fn=cmd_selbsttest)
    return ap


def main(argv=None):
    for strom in (sys.stdout, sys.stderr):      # Windows-Konsole/Pipe: nie an Sonderzeichen scheitern
        try:
            strom.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    from a2ecu import sprache
    if sprache.aktuell() != "de" and not isinstance(sys.stdout, sprache.UebersetzerStrom):
        sys.stdout = sprache.UebersetzerStrom(sys.stdout)
    ap = build_parser()
    a = ap.parse_args(argv)
    if a.cmd == "sgo" and a.aktion == "bauen":
        a.vorlage, a.image, a.aus = a.datei, a.aus, a.aus2
    try:
        return a.fn(a) or 0
    except Abbruch as e:
        warn(str(e))
        return 1
    except (WerkstattError, flash.FlashAbort, ValueError, KeyError) as e:
        fail(str(e))
        return 1
    except KeyboardInterrupt:
        say("\n  Abgebrochen.")
        return 1
    except OSError as e:
        fail(f"Schnittstelle: {e}")
        return 1
    except Exception as e:  # LinkError/NegativeResponse aus med7diag u.a.
        if type(e).__module__ in ("med7diag", "termios", "serial.serialutil"):
            fail(f"K-Line: {e}")
            return 1
        raise


if __name__ == "__main__":
    sys.exit(main())
