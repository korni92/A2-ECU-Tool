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
import shutil
import re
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
        with open(self.meta_path, encoding="utf-8") as f:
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
        with open(os.path.join(d, "geraet.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2, ensure_ascii=False)
        return cls(root, name)

    def save(self):
        tmp = self.meta_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.meta, f, indent=2, ensure_ascii=False)
        os.replace(tmp, self.meta_path)

    def verlauf(self, **rec):
        rec = {"zeit": now(), **rec}
        with open(os.path.join(self.root, "protokoll", "verlauf.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def protokoll_pfad(self, art):
        return os.path.join(self.root, "protokoll", f"{time.strftime('%Y%m%d_%H%M%S')}_{art}.jsonl")

    # ------------------------------------------------------------------ Originale
    def _store_original(self, data, filename, art, quelle, extra=None):
        h = sha256(data)
        for o in self.meta["originale"]:
            if o["sha256"] == h:
                return o, False
        oid = f"o{self._naechste('original', 'o', [o['id'] for o in self.meta['originale']])}"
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

    def _naechste(self, art, prefix, vorhanden):
        """Laufende Nummer, die nach dem Entfernen nie wiederverwendet wird."""
        z = self.meta.setdefault("zaehler", {})
        hoechste = max([int(i[len(prefix):]) for i in vorhanden if i[len(prefix):].isdigit()] + [z.get(art, 0)])
        z[art] = hoechste + 1
        return hoechste + 1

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
                                              {"bereiche": [[a, e] for a, e in covered], "notiz": notiz,
                                               "pruefsumme": self.pruefe(bytes(img))})
            return [rec, img_rec]
        if art is None:
            if len(data) == p.image_size:
                art = "flash"
            elif len(data) in (512, 1024):
                art = "eeprom"
            else:
                raise WerkstattError(f"Art von {base} unklar ({len(data)} Byte) - --art angeben")
        extra = {"notiz": notiz}
        if art == "flash":
            data = self._normalize_flash(data)
            extra["pruefsumme"] = self.pruefe(data)
        rec, new = self._store_original(data, base, art, path, extra)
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
        """Importierte SGO als Vorlage (zuerst eine passende, dann eine fremde) oder None."""
        for art in ("sgo", "sgo_fremd"):
            for o in self.meta["originale"]:
                if o["art"] == art:
                    return o
        return None

    EINGEBAUT = {"id": "eingebaut", "art": "eingebaut", "datei": "eingebaute Vorlage"}

    def sgo_vorlage_sgo(self):
        """(Sgo, record) zum Bauen und fuer das Login: importierte Vorlage, sonst die eingebaute (MED7).
        Wirft WerkstattError, wenn es keine gibt."""
        v = self.sgo_vorlage()
        if v is not None:
            return sgomod.Sgo.parse(self.read_original(v["id"])), v
        e = sgomod.eingebaute_vorlage(self.profile.key)
        if e is None:
            raise WerkstattError("Keine SGO-Vorlage importiert (z.B. eine Original-SGO dieses Steuergeraets) - "
                                 "fuer dieses Profil gibt es keine eingebaute")
        return e, self.EINGEBAUT

    # ------------------------------------------------------------------ Staende
    def staende(self):
        d = os.path.join(self.root, "staende")
        out = []
        for n in sorted(os.listdir(d)):
            p = os.path.join(d, n, "stand.json")
            if os.path.exists(p):
                with open(p, encoding="utf-8") as f:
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

    def stand_neu(self, name, basis, patches=(), uebernahmen=(), notiz="", bootbereich=False, datei=None):
        """Neuer Stand aus Basis + Aenderungen. Pruefsummen werden GEPRUEFT und vermerkt,
        aber nie veraendert - korrigieren nur ueber stand_korrigieren() auf ausdruecklichen Wunsch.
        datei: komplettes Flash-Image (.bin/.sgo) als Inhalt; bootbereich: Aenderungen im
        Bootbereich erlauben (nur Profile mit Bootmode, nur mit Warnung beim Schreiben)."""
        self._check_name(name)
        if bootbereich and not self.profile.bootmode:
            raise WerkstattError(f"{self.profile.key}: Bootbereich kann nicht geschrieben werden "
                                 "(kein Bootmode; der Bootloader schuetzt sich beim OBD-Flashen selbst)")
        basis_img = self.basis_image(basis)
        img = bytearray(basis_img)
        base = self.profile.image_base
        aenderungen = []
        if datei:
            src = bytearray(self._load_foreign(datei))
            ps, pe = self.profile.protected[0] - base, self.profile.protected[1] - base + 1
            boot_behalten = False
            if all(b == 0xFF for b in src[ps:pe]) and not all(b == 0xFF for b in img[ps:pe]):
                # Entpackte SGO / BIN ohne Bootbereich: Bootbereich der Basis (Steuergeraet) beibehalten
                src[ps:pe] = img[ps:pe]
                boot_behalten = True
            ch = {"art": "komplett", "quelle": os.path.basename(datei), "sha256_quelle": sha256(bytes(src)),
                  "geaenderte_bytes": sum(1 for x, y in zip(img, src) if x != y)}
            if boot_behalten:
                ch["bootbereich_beibehalten"] = True
            aenderungen.append(ch)
            img[:] = src
        for spec in patches:
            adr, vals = spec.split("=")
            adr = int(adr, 0)
            vals = bytes(int(v, 0) for v in vals.split(","))
            off = adr - base if adr >= base else adr
            self._check_range(off, len(vals))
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
            self._check_range(oa, oe - oa + 1)
            aenderungen.append({"art": "uebernahme", "quelle": src_path, "sha256_quelle": sha256(src),
                                "von": f"0x{base + oa:06X}", "bis": f"0x{base + oe:06X}",
                                "alt_sha": sha256(bytes(img[oa:oe + 1]))[:16],
                                "neu_sha": sha256(src[oa:oe + 1])[:16]})
            img[oa:oe + 1] = src[oa:oe + 1]
        boot_neu = self.bootbereich_abweichung(img)
        if boot_neu and not bootbereich:
            raise WerkstattError(f"Aenderung im Bootbereich ({boot_neu} Byte anders als im Original) - "
                                 "nur mit --bootbereich erlaubt")
        return self._stand_speichern(name, basis, bytes(img), aenderungen, notiz)

    def stand_korrigieren(self, ref, name=None, notiz=""):
        """Legt einen NEUEN Stand mit korrigierten Pruefsummen an. Nur auf ausdruecklichen Wunsch."""
        s = self.stand(ref)
        img = self.stand_image(s)
        new, text = checksums.fix(self.profile.key, img)
        if new == img:
            raise WerkstattError("Pruefsummen stimmen bereits - nichts zu korrigieren")
        diffs = [i for i in range(len(img)) if img[i] != new[i]]
        name = name or f"{s['name']}_ks"
        ch = [{"art": "pruefsumme_korrigiert", "text": text,
               "adressen": [f"0x{self.profile.image_base + i:06X}" for i in diffs[:64]]}]
        return self._stand_speichern(name, s["id"], new, ch, notiz or f"Pruefsummen von {s['id']} korrigiert")

    def pruefe(self, img):
        """Pruefsummen-Pruefung (nur lesen)."""
        return checksums.check(self.profile.key, img)

    def ident_original(self):
        """(ident_bytes, original_id) des Ident-Bereichs aus dem ersten Flash-Original (= Identitaet dieses
        Steuergeraets), oder (None, None)."""
        p = self.profile
        if not p.ident_bereich:
            return None, None
        org = [o for o in self.flash_originale() if o["art"] == "flash"]
        if not org:
            return None, None
        ia, ie = p.ident_bereich
        img = self.read_original(org[0]["id"])
        return bytes(img[ia - p.image_base:ie - p.image_base + 1]), org[0]["id"]

    def ident_setzen(self, img, ident):
        """Ident-Bereich setzen und - wenn der Bootbereich mitgeschrieben wird - die Ident-Sicherung im
        Bootbereich gleich mitziehen (sonst kaeme beim naechsten normalen Flashen der alte Ident zurueck).
        Beide Bereiche zaehlen in keiner Pruefsumme (Multipoint endet bei 0x80FBFF, ROMSYS-Fenster)."""
        p = self.profile
        ia, ie = p.ident_bereich
        out = bytearray(img)
        out[ia - p.image_base:ie - p.image_base + 1] = ident
        if p.ident_sicherung:
            sa, se = p.ident_sicherung
            n = min(se - sa + 1, len(ident))
            out[sa - p.image_base:sa - p.image_base + n] = ident[:n]
        return out

    def bootbereich_im_steuergeraet(self):
        """(image, herkunft) mit dem Bootbereich, der vermutlich im Steuergeraet steht: zuletzt erfolgreich
        geflashter Stand (z.B. nach Chip-Erase), sonst erstes Flash-Original. (None, grund) wenn unbekannt."""
        bb = self.meta.get("bootbereich") or {}
        try:
            if bb.get("stand"):
                return self.stand_image(self.stand(bb["stand"])), f"Stand {bb['stand']} (zuletzt geflasht)"
            if bb.get("original"):
                return self.read_original(bb["original"]), f"Original {bb['original']}"
        except Exception:
            pass
        if (self.meta.get("im_steuergeraet") or {}).get("stand", "").startswith("UNSICHER") and bb.get("unsicher"):
            return None, "letzter Flashvorgang unsicher"
        org = [o for o in self.flash_originale() if o["art"] == "flash"]
        if org:
            return self.read_original(org[0]["id"]), f"Original {org[0]['id']}"
        return None, "kein Flash-Original importiert"

    def bootbereich_abweichung(self, img):
        """Anzahl Bytes im Bootbereich, die vom ersten Flash-Original abweichen (0 = gleich)."""
        org = [o for o in self.flash_originale() if o["art"] == "flash"]
        if not org:
            return 0  # nur SGO-Images: Bootbereich nicht enthalten, kein Vergleich moeglich
        ref = self.read_original(org[0]["id"])
        p = self.profile
        a, e = p.protected[0] - p.image_base, p.protected[1] - p.image_base + 1
        return sum(1 for x, y in zip(img[a:e], ref[a:e]) if x != y)

    def _check_name(self, name):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
            raise WerkstattError("Standname nur aus Buchstaben, Ziffern, _ . -")
        if any(s["name"] == name for s in self.staende()):
            raise WerkstattError(f"Stand {name!r} existiert schon")

    def _stand_speichern(self, name, basis, img, aenderungen, notiz):
        self._check_name(name)
        cs_info = self.pruefe(img)
        boot = self.bootbereich_abweichung(img)
        nr = self._naechste("stand", "s", [s["id"] for s in self.staende()])
        sid = f"s{nr}"
        ordner = f"{nr:03d}_{name}"
        d = os.path.join(self.root, "staende", ordner)
        os.makedirs(d)
        with open(os.path.join(d, "image.bin"), "wb") as f:
            f.write(img)
        os.chmod(os.path.join(d, "image.bin"), stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        rec = {"id": sid, "name": name, "ordner": ordner, "basis": basis, "erstellt": now(),
               "notiz": notiz, "aenderungen": aenderungen, "pruefsumme": cs_info,
               "bootbereich_abweichend": boot,
               "sha256": sha256(bytes(img)), "sgo": None, "geflasht": []}
        with open(os.path.join(d, "stand.json"), "w", encoding="utf-8") as f:
            json.dump(rec, f, indent=2, ensure_ascii=False)
        self.verlauf(aktion="stand_neu", id=sid, name=name, basis=basis, sha256=rec["sha256"],
                     pruefsumme_ok=cs_info["ok"], bootbereich=boot)
        return rec

    def _load_foreign(self, path):
        with open(path, "rb") as f:
            data = f.read()
        if data[:17] == sgomod.MAGIC:
            return bytes(sgomod.Sgo.parse(data).image(self.profile.image_base, self.profile.image_size))
        return self._normalize_flash(data)

    def _check_range(self, off, n):
        if off < 0 or off + n > self.profile.image_size:
            raise WerkstattError(f"Aenderung bei Offset 0x{off:X} ausserhalb des Images")

    def sgo_bild(self, path):
        """Was nach dem Flashen dieser SGO im Steuergeraet steht: vollstaendiges Flash-Original
        (falls vorhanden) mit den SGO-Bloecken darueber. Gibt (image, sgo, rohdaten) zurueck."""
        with open(path, "rb") as f:
            raw = f.read()
        if raw[:17] != sgomod.MAGIC:
            raise WerkstattError(f"{os.path.basename(path)} ist keine SGO-Datei")
        x = sgomod.Sgo.parse(raw)
        p = self.profile
        if profiles.guess_from_sgo(x) != p.key:
            raise WerkstattError(f"SGO {x.name} passt nicht zum Profil {p.key}")
        for b in x.blocks:
            if b.start < p.image_base or b.end >= p.image_base + p.image_size:
                raise WerkstattError(f"SGO-Block 0x{b.start:06X}-0x{b.end:06X} liegt ausserhalb des Flashs")
            if not (b.erase[1] < p.protected[0] or b.erase[0] > p.protected[1]):
                raise WerkstattError(f"SGO-Block 0x{b.start:06X}-0x{b.end:06X} beruehrt den Bootbereich - "
                                     "ueber OBD nicht erlaubt")
        full = [o for o in self.flash_originale() if o["art"] == "flash"]
        img = bytearray(self.read_original(full[0]["id"]) if full else b"\xff" * p.image_size)
        for b in x.blocks:
            o = b.start - p.image_base
            img[o:o + b.size] = x.plain(b)
        return bytes(img), x, raw

    def stand_aus_sgo(self, path, notiz=""):
        """Legt fuer eine fertige SGO-Datei einen Stand an (oder findet ihn wieder).
        Die SGO wird unveraendert uebernommen, nicht neu gebaut."""
        img, x, raw = self.sgo_bild(path)
        h_img, h_raw = sha256(img), sha256(raw)
        for st in self.staende():
            if st["sha256"] == h_img and (st.get("sgo") or {}).get("sha256") == h_raw:
                return st
        recs = self.importieren(path, notiz=notiz or "zum Flashen")
        full = [o for o in self.flash_originale() if o["art"] == "flash"]
        basis = full[0]["id"] if full else recs[-1]["id"]
        base = re.sub(r"[^A-Za-z0-9_.-]", "_", os.path.splitext(os.path.basename(path))[0])[:40]
        name, i = f"sgo_{base}", 1
        while any(st["name"] == name for st in self.staende()):
            i += 1
            name = f"sgo_{base}_{i}"
        ch = [{"art": "sgo", "quelle": os.path.basename(path), "sha256_quelle": h_raw,
               "bloecke": [[f"0x{b.start:06X}", f"0x{b.end:06X}"] for b in x.blocks]}]
        st = self._stand_speichern(name, basis, img, ch, notiz or f"SGO-Datei {os.path.basename(path)}")
        fn = f"{st['ordner']}.sgo"
        with open(os.path.join(self.root, "staende", st["ordner"], fn), "wb") as f:
            f.write(raw)
        st["sgo"] = {"datei": fn, "vorlage": recs[0]["id"], "art": "SGO-Datei unveraendert", "sha256": h_raw,
                     "bloecke": [[f"0x{b.start:06X}", f"0x{b.end:06X}", f"{b.checksum:04X}"] for b in x.blocks]}
        self._save_stand(st)
        return st

    def stand_sgo(self, s, vorlage_id=None, experimentell_ok=False):
        img = self.stand_image(s)
        new, art, v = self.sgo_bauen(img, f"{self.name}_{s['name']}", vorlage_id, experimentell_ok)
        return self._sgo_ablegen(s, new, art, v)

    def sgo_bauen(self, img, name_hint, vorlage_id=None, experimentell_ok=False, layout=None):
        """SGO fuer ein Image bauen (Vorlage: importierte SGO). layout: eigene Blockaufteilung
        ((start, ende), ...), z.B. je Sektor. Gibt (sgo, art, vorlage-record) zurueck."""
        if vorlage_id:
            v = self.original(vorlage_id)
            tmpl = sgomod.Sgo.parse(self.read_original(v["id"]))
        else:
            tmpl, v = self.sgo_vorlage_sgo()
        p = self.profile
        prot_hit = [b for b in tmpl.blocks if not (b.erase[1] < p.protected[0] or b.erase[0] > p.protected[1])]
        layout_belegt = bool(p.sgo_layout) and (p.obd_write or getattr(p.caps, "sgo_builtin", False)) and p.obd_flash.startswith("belegt")
        eingebaut = v is self.EINGEBAUT
        if layout is not None or prot_hit or eingebaut or profiles.guess_from_sgo(tmpl) != p.key:
            if not (experimentell_ok or layout_belegt):
                raise WerkstattError("Vorlage passt nicht zur Blockaufteilung dieses Profils (fremde SGO oder "
                                     "Bootbereich). Mit --experimentell wird eine neue Aufteilung erzeugt.")
            if layout is not None:
                pass
            elif p.sgo_layout:
                layout = p.sgo_layout
            else:
                start = p.protected[1] + 1
                data_start = p.image_base + p.image_size - 0x20000
                layout = ((start, data_start - 1), (data_start, p.image_base + p.image_size - 1))
            blocks = [(a, img[a - p.image_base:e - p.image_base + 1], p.sgo_format) for a, e in layout]
            name, version = tmpl.name, tmpl.version or "0000"
            if eingebaut or profiles.guess_from_sgo(tmpl) != p.key:
                m = (re.search(rb"(0\d\d906\d\d\d[A-Z]{0,2})\s+ME?D?7[\d.]*\s+(\d{4})", img)
                     or re.search(rb"(0\d\d906\d\d\d[A-Z]{0,2})\s+MARELLI\s+4MV\s+(\d{4})", img))
                name, version = ((f"{m.group(1).decode()}_{m.group(2).decode()}.sgm", m.group(2).decode()) if m
                                 else (f"{name_hint}.sgm", "0000"))
            new = sgomod.synthesize(tmpl, name, version, blocks)
            art = ("neu erzeugt (Aufteilung am Geraet belegt)" if p.sgo_layout and layout_belegt
                   else "neu erzeugt (EXPERIMENTELL)")
            if eingebaut:
                art += ", eingebaute Vorlage (nur aus der eigenen Datenbank, ohne importierte SGO)"
            if len(layout) > 3:
                art = f"neu erzeugt ({len(layout)} Sektoren)"
        else:
            new = tmpl.rebuild(img, p.image_base, sgomod.default_block_checksum)
            art = "aus Vorlage"
        back = new.image(p.image_base, p.image_size)
        for b in new.blocks:
            o = b.start - p.image_base
            if bytes(back[o:o + b.size]) != img[o:o + b.size]:
                raise WerkstattError("Gegenprobe der SGO fehlgeschlagen")
        return new, art, v

    def _sgo_ablegen(self, s, new, art, v):
        fn = f"{s['ordner']}.sgo"
        path = os.path.join(self.root, "staende", s["ordner"], fn)
        with open(path, "wb") as f:
            f.write(new.raw)
        s["sgo"] = {"datei": fn, "vorlage": v["id"], "art": art, "sha256": sha256(new.raw),
                    "bloecke": [[f"0x{b.start:06X}", f"0x{b.end:06X}", f"{b.checksum:04X}"] for b in new.blocks]}
        self._save_stand(s)
        return path, new

    def stand_mit_sgo(self, name, basis, img, aenderungen, notiz, new, art, v):
        """Stand aus einem fertigen Image samt bereits gebauter SGO ablegen (BIN ueber OBD)."""
        h_img, h_sgo = sha256(bytes(img)), sha256(new.raw)
        for st in self.staende():
            if st["sha256"] == h_img and (st.get("sgo") or {}).get("sha256") == h_sgo:
                return st
        base = re.sub(r"[^A-Za-z0-9_.-]", "_", name)[:48] or "stand"
        name, i = base, 1
        while any(st["name"] == name for st in self.staende()):
            i += 1
            name = f"{base}_{i}"
        st = self._stand_speichern(name, basis, bytes(img), aenderungen, notiz)
        self._sgo_ablegen(st, new, art, v)
        return self.stand(st["id"])

    def _save_stand(self, s):
        with open(os.path.join(self.root, "staende", s["ordner"], "stand.json"), "w", encoding="utf-8") as f:
            json.dump(s, f, indent=2, ensure_ascii=False)

    def merke_bootbereich(self, stand=None, original=None, unsicher=False):
        """Welcher Bootbereich steht im Steuergeraet? Nur Wege, die ihn wirklich schreiben (Chip-Erase,
        Bootmode) oder lesen (Flash aus dem Steuergeraet gelesen), aendern das - eine SGO nicht."""
        self.meta["bootbereich"] = {"stand": stand, "original": original, "unsicher": unsicher, "seit": now()}
        self.save()

    def merke_geflasht(self, s, methode, ergebnis, protokoll, unveraendert=False):
        """unveraendert=True: Abbruch, bevor geloescht wurde - Steuergeraet-Inhalt bleibt wie vorher."""
        s["geflasht"].append({"zeit": now(), "methode": methode, "ergebnis": ergebnis, "protokoll": protokoll})
        self._save_stand(s)
        if methode in ("obd_bin_chiperase", "bootmode") and not unveraendert:
            self.meta["bootbereich"] = {"stand": s["id"] if ergebnis == "ok" else None, "original": None,
                                        "unsicher": ergebnis != "ok", "seit": now()}
        if ergebnis == "ok":
            self.meta["im_steuergeraet"] = {"stand": s["id"], "sha256": s["sha256"], "seit": now(), "methode": methode}
        elif not unveraendert:
            self.meta["im_steuergeraet"] = {"stand": f"UNSICHER (Fehlversuch mit {s['id']}: {ergebnis[:60]})",
                                            "sha256": None, "seit": now(), "methode": methode}
        self.save()
        self.verlauf(aktion="flash", stand=s["id"], methode=methode, ergebnis=ergebnis, protokoll=protokoll)

    # ------------------------------------------------------------------ Entfernen
    def entfernen_pruefen(self, ref):
        """Was beim Entfernen von ref (oN / sN) passiert. Gibt (art, record, hindernisse, warnungen) zurueck.
        Hindernisse verhindern das Entfernen (z.B. Staende, die darauf aufbauen)."""
        hin, warn = [], []
        if re.fullmatch(r"o\d+", ref):
            o = self.original(ref)
            abh = [s for s in self.staende() if s["basis"] == ref]
            if abh:
                hin.append("Staende bauen darauf auf: " + ", ".join(f"{s['id']} {s['name']}" for s in abh))
            entpackt = [x for x in self.meta["originale"] if x.get("quelle") == f"{ref} entpackt"]
            for x in entpackt:
                if any(s["basis"] == x["id"] for s in self.staende()):
                    hin.append(f"{x['id']} (aus dieser SGO entpackt) ist Basis eines Stands")
            gleiche = [x for x in self.meta["originale"] if x["art"] == o["art"] and x["id"] != ref]
            if o["art"] == "flash" and not gleiche:
                warn.append("Das ist das EINZIGE vollstaendige Flash-Original: danach gibt es keinen Rueckweg "
                            "mehr, Flashen ist dann gesperrt.")
            if o["art"] == "eeprom" and not gleiche:
                warn.append("Das ist das EINZIGE EEPROM-Original: das Backup ist danach unvollstaendig.")
            if any((s.get("sgo") or {}).get("vorlage") == ref for s in self.staende()):
                warn.append("Diese SGO war Vorlage fuer gebaute Staende (deren SGOs bleiben erhalten).")
            if entpackt:
                warn.append("Mit entfernt: " + ", ".join(f"{x['id']} {x['datei']}" for x in entpackt))
            return "original", o, hin, warn
        s = self.stand(ref)
        abh = [x for x in self.staende() if x["basis"] == s["id"]]
        if abh:
            hin.append("Staende bauen darauf auf: " + ", ".join(f"{x['id']} {x['name']}" for x in abh))
        ims = (self.meta.get("im_steuergeraet") or {}).get("stand")
        if ims == s["id"]:
            warn.append("Dieser Stand ist laut Werkstatt gerade im Steuergeraet.")
        return "stand", s, hin, warn

    def entfernen(self, ref):
        """Original oder Stand endgueltig entfernen (Dateien geloescht, Vorgang im Verlauf)."""
        art, rec, hin, warn = self.entfernen_pruefen(ref)
        if hin:
            raise WerkstattError(f"{ref} kann nicht entfernt werden: " + "; ".join(hin))
        weg = []
        if art == "original":
            mit = [rec] + [x for x in self.meta["originale"] if x.get("quelle") == f"{ref} entpackt"]
            for x in mit:
                pfad = os.path.join(self.root, "original", x["datei"])
                if os.path.exists(pfad):
                    os.chmod(pfad, stat.S_IWUSR | stat.S_IRUSR)
                    os.remove(pfad)
                self.meta["originale"] = [y for y in self.meta["originale"] if y["id"] != x["id"]]
                weg.append(x)
            self.save()
        else:
            d = os.path.join(self.root, "staende", rec["ordner"])
            for fn in os.listdir(d):
                os.chmod(os.path.join(d, fn), stat.S_IWUSR | stat.S_IRUSR)
            shutil.rmtree(d)
            weg.append(rec)
        for x in weg:
            self.verlauf(aktion="entfernt", id=x["id"], datei=x.get("datei") or x.get("ordner"),
                         sha256=x.get("sha256"))
        return weg

    def backup_status(self):
        """(flash_record|None, eeprom_record|None): vollstaendiges Backup = Flash UND EEPROM."""
        fl = next((o for o in self.meta["originale"] if o["art"] == "flash"), None)
        ee = next((o for o in self.meta["originale"] if o["art"] == "eeprom"), None)
        return fl, ee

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
