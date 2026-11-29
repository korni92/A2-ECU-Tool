"""
Werkstatt: Ablage je Steuergeraet mit Originalen, Versuchsstaenden und Verlauf.

werkstatt/<geraet>/
  geraet.json        Profil, Notizen, Originale, was zuletzt im Steuergeraet ist
  original/          importierte Originale, schreibgeschuetzt, mit SHA-256
  staende/<nr>_<n>/  image.bin, stand.json (Basis, Aenderungen, Pruefsummen), *.sgo
  protokoll/         jede Flash-/Lesesitzung als JSONL, verlauf.jsonl

Grundsatz: Originale werden nie veraendert; jeder Stand ist aus Basis +
Aenderungsliste reproduzierbar; vor jedem Schreiben muss ein Rueckweg existieren.
"""
import hashlib
import json
import os
import re
import shutil
import stat
import time

from . import checksums, profiles, sgo as sgomod


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


class WerkstattError(Exception):
    pass


class Geraet:
    def __init__(self, root, name):
        self.root = os.path.join(root, name)
        self.name = name
        self.meta_path = os.path.join(self.root, "geraet.json")
        if not os.path.exists(self.meta_path):
            raise WerkstattError(f"Geraet {name!r} nicht angelegt ({self.root})")
        with open(self.meta_path) as f:
            self.meta = json.load(f)
        self.profile = profiles.get(self.meta["profil"])

    # ------------------------------------------------------------------ anlegen
    @classmethod
    def anlegen(cls, root, name, profil, notiz=""):
        profiles.get(profil)
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
            raise WerkstattError("Name nur aus Buchstaben, Ziffern, _ . -")
        d = os.path.join(root, name)
        if os.path.exists(os.path.join(d, "geraet.json")):
            raise WerkstattError(f"Geraet {name!r} existiert bereits")
        for sub in ("original", "staende", "protokoll"):
            os.makedirs(os.path.join(d, sub), exist_ok=True)
        meta = {"name": name, "profil": profil, "notiz": notiz, "angelegt": now(),
                "originale": [], "im_steuergeraet": None}
        with open(os.path.join(d, "geraet.json"), "w") as f:
            json.dump(meta, f, indent=2, ensure_ascii=False)
        return cls(root, name)

    def save(self):
        tmp = self.meta_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.meta, f, indent=2, ensure_ascii=False)
        os.replace(tmp, self.meta_path)

    def verlauf(self, **rec):
        rec = {"zeit": now(), **rec}
        with open(os.path.join(self.root, "protokoll", "verlauf.jsonl"), "a") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def protokoll_pfad(self, art):
        return os.path.join(self.root, "protokoll", f"{time.strftime('%Y%m%d_%H%M%S')}_{art}.jsonl")

    # ------------------------------------------------------------------ Originale
    def _store_original(self, data, filename, art, quelle, extra=None):
        h = sha256(data)
        for o in self.meta["originale"]:
            if o["sha256"] == h:
                return o, False
        oid = f"o{len(self.meta['originale']) + 1}"
        fn = f"{oid}_{filename}"
        path = os.path.join(self.root, "original", fn)
        with open(path, "wb") as f:
            f.write(data)
        os.chmod(path, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        rec = {"id": oid, "datei": fn, "art": art, "groesse": len(data), "sha256": h,
               "quelle": quelle, "importiert": now(), **(extra or {})}
        self.meta["originale"].append(rec)
        self.save()
        self.verlauf(aktion="import", id=oid, art=art, sha256=h, quelle=quelle)
        return rec, True

    def importieren(self, path, art=None, notiz=""):
        with open(path, "rb") as f:
            data = f.read()
        base = os.path.basename(path)
        p = self.profile
        if data[:17] == sgomod.MAGIC:
            s = sgomod.Sgo.parse(data)
            if profiles.guess_from_sgo(s) != p.key:
                rec, _ = self._store_original(data, base, "sgo_fremd", path,
                                              {"sgo_name": s.name, "notiz": notiz or "nur als Vorlage (anderes Steuergeraet)"})
                return [rec]
            rec, new = self._store_original(data, base, "sgo", path, {"sgo_name": s.name, "notiz": notiz})
            img = s.image(p.image_base, p.image_size)
            covered = [(b.start, b.end) for b in s.blocks
                       if p.image_base <= b.start and b.end < p.image_base + p.image_size]
            img_rec, _ = self._store_original(bytes(img), base + ".image.bin", "flash_aus_sgo", f"{rec['id']} entpackt",
                                              {"bereiche": [[a, e] for a, e in covered], "notiz": notiz})
            return [rec, img_rec]
        if art is None:
            if len(data) == p.image_size:
                art = "flash"
            elif len(data) in (512, 1024):
                art = "eeprom"
            else:
                raise WerkstattError(f"Art von {base} unklar ({len(data)} Byte) - --art angeben")
        if art == "flash":
            data = self._normalize_flash(data)
        rec, new = self._store_original(data, base, art, path, {"notiz": notiz})
        return [rec]

    def _normalize_flash(self, data):
        if self.profile.key == "4mv" and b"AMERLL IoBtoM4" in data:
            data = bytes(b for i in range(0, len(data), 2) for b in (data[i + 1], data[i]))
        if len(data) != self.profile.image_size:
            raise WerkstattError(f"Flash-Image hat {len(data)} Byte, Profil erwartet {self.profile.image_size}")
        return data

    def original(self, oid):
        for o in self.meta["originale"]:
            if o["id"] == oid:
                return o
        raise WerkstattError(f"Original {oid} unbekannt")

    def read_original(self, oid):
        o = self.original(oid)
        with open(os.path.join(self.root, "original", o["datei"]), "rb") as f:
            data = f.read()
        if sha256(data) != o["sha256"]:
            raise WerkstattError(f"Original {oid} ist veraendert worden (SHA-256 stimmt nicht)!")
        return data

    def flash_originale(self):
        return [o for o in self.meta["originale"] if o["art"] in ("flash", "flash_aus_sgo")]

    def sgo_vorlage(self):
        for art in ("sgo", "sgo_fremd"):
            for o in self.meta["originale"]:
                if o["art"] == art:
                    return o
        return None

    # ------------------------------------------------------------------ Staende
    def staende(self):
        d = os.path.join(self.root, "staende")
        out = []
        for n in sorted(os.listdir(d)):
            p = os.path.join(d, n, "stand.json")
            if os.path.exists(p):
                with open(p) as f:
                    out.append(json.load(f))
        return out

    def stand(self, ref):
        for s in self.staende():
            if ref in (s["id"], s["name"], s["ordner"]):
                return s
        raise WerkstattError(f"Stand {ref!r} unbekannt")

    def stand_image(self, s):
        with open(os.path.join(self.root, "staende", s["ordner"], "image.bin"), "rb") as f:
            data = f.read()
        if sha256(data) != s["sha256"]:
            raise WerkstattError(f"Stand {s['id']} ist veraendert worden (SHA-256 stimmt nicht)!")
        return data

    def basis_image(self, ref):
        if re.fullmatch(r"o\d+", ref):
            o = self.original(ref)
            if o["art"] not in ("flash", "flash_aus_sgo"):
                raise WerkstattError(f"{ref} ist kein Flash-Image")
            return self.read_original(ref)
        return self.stand_image(self.stand(ref))

    def stand_neu(self, name, basis, patches=(), uebernahmen=(), notiz="", ohne_pruefsumme=False,
                  me7sum_bestaetigt=False):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
            raise WerkstattError("Standname nur aus Buchstaben, Ziffern, _ . -")
        if any(s["name"] == name for s in self.staende()):
            raise WerkstattError(f"Stand {name!r} existiert schon")
        img = bytearray(self.basis_image(basis))
        base = self.profile.image_base
        aenderungen = []
        for spec in patches:
            adr, vals = spec.split("=")
            adr = int(adr, 0)
            vals = bytes(int(v, 0) for v in vals.split(","))
            off = adr - base if adr >= base else adr
            self._check_patch(off, len(vals))
            aenderungen.append({"art": "patch", "adresse": f"0x{base + off:06X}",
                                "alt": img[off:off + len(vals)].hex(" "), "neu": vals.hex(" ")})
            img[off:off + len(vals)] = vals
        for spec in uebernahmen:
            # DATEI:START-ENDE  (CPU-Adressen, Ende inklusive)
            m = re.fullmatch(r"(.+):(0x[0-9A-Fa-f]+|\d+)-(0x[0-9A-Fa-f]+|\d+)", spec)
            if not m:
                raise WerkstattError("Uebernahme: DATEI:START-ENDE, z.B. andere.bin:0x57EB0-0x57EBF")
            src_path, a, e = m.group(1), int(m.group(2), 0), int(m.group(3), 0)
            src = self._load_foreign(src_path)
            oa, oe = (a - base if a >= base else a), (e - base if e >= base else e)
            self._check_patch(oa, oe - oa + 1)
            aenderungen.append({"art": "uebernahme", "quelle": src_path, "sha256_quelle": sha256(src),
                                "von": f"0x{base + oa:06X}", "bis": f"0x{base + oe:06X}",
                                "alt_sha": sha256(bytes(img[oa:oe + 1]))[:16],
                                "neu_sha": sha256(src[oa:oe + 1])[:16]})
            img[oa:oe + 1] = src[oa:oe + 1]
        cs_info = self._pruefsumme(img, ohne_pruefsumme, me7sum_bestaetigt, changed=bool(aenderungen))
        nr = len(self.staende()) + 1
        sid = f"s{nr}"
        ordner = f"{nr:03d}_{name}"
        d = os.path.join(self.root, "staende", ordner)
        os.makedirs(d)
        with open(os.path.join(d, "image.bin"), "wb") as f:
            f.write(img)
        os.chmod(os.path.join(d, "image.bin"), stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        rec = {"id": sid, "name": name, "ordner": ordner, "basis": basis, "erstellt": now(),
               "notiz": notiz, "aenderungen": aenderungen, "pruefsumme": cs_info,
               "sha256": sha256(bytes(img)), "sgo": None, "geflasht": []}
        with open(os.path.join(d, "stand.json"), "w") as f:
            json.dump(rec, f, indent=2, ensure_ascii=False)
        self.verlauf(aktion="stand_neu", id=sid, name=name, basis=basis, sha256=rec["sha256"])
        return rec

    def _load_foreign(self, path):
        with open(path, "rb") as f:
            data = f.read()
        if data[:17] == sgomod.MAGIC:
            return bytes(sgomod.Sgo.parse(data).image(self.profile.image_base, self.profile.image_size))
        return self._normalize_flash(data)

    def _check_patch(self, off, n):
        p = self.profile
        ps, pe = p.protected[0] - p.image_base, p.protected[1] - p.image_base
        if off < 0 or off + n > p.image_size:
            raise WerkstattError(f"Aenderung bei Offset 0x{off:X} ausserhalb des Images")
        if not (off + n - 1 < ps or off > pe):
            raise WerkstattError("Aenderung im geschuetzten Bootbereich - nicht erlaubt")

    def _pruefsumme(self, img, ohne, me7sum_ok, changed):
        p = self.profile
        if p.rom_checksum == "4mv":
            if ohne:
                return {"verfahren": "4mv", "status": "NICHT korrigiert (auf Wunsch)"}
            old, new = checksums.mv4_fix(img)
            return {"verfahren": "4mv", "status": "korrigiert" if old != new else "stimmte",
                    "alt": f"{old[0]:04X}/{old[1]:04X}", "neu": f"{new[0]:04X}/{new[1]:04X}"}
        if p.rom_checksum == "me7sum":
            if not changed:
                return {"verfahren": "me7sum", "status": "unveraendert"}
            if me7sum_ok:
                return {"verfahren": "me7sum", "status": "vom Anwender als korrigiert bestaetigt"}
            if ohne:
                return {"verfahren": "me7sum", "status": "NICHT korrigiert (auf Wunsch)"}
            raise WerkstattError("ME7/MED7-Pruefsummen sind nicht eingebaut: Image mit ME7Sum korrigieren und als "
                                 "Uebernahme/Import einlesen, dann --me7sum-ok angeben (oder --ohne-pruefsumme).")
        return {"verfahren": "", "status": "-"}

    def stand_sgo(self, s, vorlage_id=None, experimentell_ok=False):
        img = self.stand_image(s)
        v = self.original(vorlage_id) if vorlage_id else self.sgo_vorlage()
        if v is None:
            raise WerkstattError("Keine SGO-Vorlage importiert")
        tmpl = sgomod.Sgo.parse(self.read_original(v["id"]))
        p = self.profile
        prot_hit = [b for b in tmpl.blocks if not (b.erase[1] < p.protected[0] or b.erase[0] > p.protected[1])]
        if prot_hit or profiles.guess_from_sgo(tmpl) != p.key:
            if not experimentell_ok:
                raise WerkstattError("Vorlage passt nicht zur Blockaufteilung dieses Profils (fremde SGO oder "
                                     "Bootbereich). Mit --experimentell wird eine neue Aufteilung erzeugt.")
            start = p.protected[1] + 1
            data_start = p.image_base + p.image_size - 0x20000
            blocks = [(start, img[start - p.image_base:data_start - p.image_base], p.sgo_format),
                      (data_start, img[data_start - p.image_base:], p.sgo_format)]
            name, version = tmpl.name, tmpl.version or "0000"
            if profiles.guess_from_sgo(tmpl) != p.key:
                m = re.search(rb"(0\d\d906\d\d\d[A-Z]{0,2})\s+ME?D?7[\d.]*\s+(\d{4})", img)
                name, version = ((f"{m.group(1).decode()}_{m.group(2).decode()}.sgm", m.group(2).decode()) if m
                                 else (f"{self.name}_{s['name']}.sgm", "0000"))
            new = sgomod.synthesize(tmpl, name, version, blocks)
            art = "neu erzeugt (EXPERIMENTELL)"
        else:
            new = tmpl.rebuild(img, p.image_base, sgomod.default_block_checksum)
            art = "aus Vorlage"
        back = new.image(p.image_base, p.image_size)
        for b in new.blocks:
            o = b.start - p.image_base
            if bytes(back[o:o + b.size]) != img[o:o + b.size]:
                raise WerkstattError("Gegenprobe der SGO fehlgeschlagen")
        fn = f"{s['ordner']}.sgo"
        path = os.path.join(self.root, "staende", s["ordner"], fn)
        with open(path, "wb") as f:
            f.write(new.raw)
        s["sgo"] = {"datei": fn, "vorlage": v["id"], "art": art, "sha256": sha256(new.raw),
                    "bloecke": [[f"0x{b.start:06X}", f"0x{b.end:06X}", f"{b.checksum:04X}"] for b in new.blocks]}
        self._save_stand(s)
        return path, new

    def _save_stand(self, s):
        with open(os.path.join(self.root, "staende", s["ordner"], "stand.json"), "w") as f:
            json.dump(s, f, indent=2, ensure_ascii=False)

    def merke_geflasht(self, s, methode, ergebnis, protokoll, unveraendert=False):
        """unveraendert=True: Abbruch, bevor geloescht wurde - Steuergeraet-Inhalt bleibt wie vorher."""
        s["geflasht"].append({"zeit": now(), "methode": methode, "ergebnis": ergebnis, "protokoll": protokoll})
        self._save_stand(s)
        if ergebnis == "ok":
            self.meta["im_steuergeraet"] = {"stand": s["id"], "sha256": s["sha256"], "seit": now(), "methode": methode}
        elif not unveraendert:
            self.meta["im_steuergeraet"] = {"stand": f"UNSICHER (Fehlversuch mit {s['id']}: {ergebnis[:60]})",
                                            "sha256": None, "seit": now(), "methode": methode}
        self.save()
        self.verlauf(aktion="flash", stand=s["id"], methode=methode, ergebnis=ergebnis, protokoll=protokoll)

    # ------------------------------------------------------------------ Fallnetz
    def rueckweg(self):
        """Prueft, ob ein vollstaendiges Original-Flash vorhanden ist. Gibt (ok, text) zurueck."""
        fl = [o for o in self.meta["originale"] if o["art"] == "flash"]
        from_sgo = [o for o in self.meta["originale"] if o["art"] == "flash_aus_sgo"]
        if fl:
            o = fl[0]
            self.read_original(o["id"])
            return True, f"Vollstaendiges Original {o['id']} ({o['datei']}, SHA {o['sha256'][:12]})"
        if from_sgo:
            return True, (f"Nur Original aus SGO ({from_sgo[0]['id']}): enthaelt den Bootbereich nicht, "
                          "reicht aber fuer den Rueckweg per SGO")
        return False, "Kein Original-Flash importiert - erst lesen/importieren"

    def rueckweg_stand(self):
        """Legt bei Bedarf einen Stand 'original' an (Basis = erstes Flash-Original)."""
        for s in self.staende():
            if s["name"] == "original":
                return s
        fl = self.flash_originale()
        if not fl:
            raise WerkstattError("Kein Original-Flash vorhanden")
        return self.stand_neu("original", fl[0]["id"], notiz="automatisch: Rueckweg")


def diff(a: bytes, b: bytes, base=0, max_ranges=40):
    ranges, start = [], None
    n = min(len(a), len(b))
    for i in range(n):
        if a[i] != b[i]:
            if start is None:
                start = i
        elif start is not None:
            ranges.append((start, i - 1))
            start = None
    if start is not None:
        ranges.append((start, n - 1))
    lines = [f"{sum(e - s + 1 for s, e in ranges)} Byte in {len(ranges)} Bereich(en) verschieden"]
    for s, e in ranges[:max_ranges]:
        lines.append(f"  0x{base + s:06X}-0x{base + e:06X}  {a[s:min(e + 1, s + 8)].hex(' ')} -> {b[s:min(e + 1, s + 8)].hex(' ')}")
    if len(ranges) > max_ranges:
        lines.append(f"  ... und {len(ranges) - max_ranges} weitere")
    return ranges, lines
