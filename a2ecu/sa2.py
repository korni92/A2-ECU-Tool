"""
SA2-Interpreter: rechnet aus dem Seed den Key nach dem Bytecode-Skript im SGO-Kopf.

Nur die Befehle, die an echten Steuergeraeten gegengeprueft sind:

  68 nn        LOOP  nn Durchlaeufe (bis 49)
  49           NEXT  zurueck zum Schleifenanfang
  81           RSL   32 Bit links rotieren, Carry = herausgeschobenes Bit
  82           RSR   32 Bit rechts rotieren, Carry = herausgeschobenes Bit
  93 xxxxxxxx  ADD   addieren (mod 2^32)
  87 xxxxxxxx  XOR
  4A nn        BCC   nn Bytes ueberspringen, wenn Carry = 0
  4C           END

Belegt durch:
  - 4MV-Bootloader, Routine 0x1612 (SA2 in 036906034CA_5949.sgo)
  - ME7/MED7 compute_key aus med7diag (SA2 in 022906032LP_2569.sgo, Konstante
    0x5FBD5DBD auch im MED7.5.11-Bootbereich)
Unbekannte Befehle fuehren zum Abbruch statt zu einem geratenen Key.
"""

M32 = 0xFFFFFFFF


class Sa2Error(ValueError):
    pass


def run(script: bytes, seed: int) -> int:
    v = seed & M32
    carry = 0
    pc = 0
    loop_start = None
    loop_count = 0
    steps = 0
    while pc < len(script):
        steps += 1
        if steps > 100000:
            raise Sa2Error("SA2: Endlosschleife")
        op = script[pc]
        if op == 0x68:
            loop_count = script[pc + 1]
            pc += 2
            loop_start = pc
        elif op == 0x49:
            if loop_start is None:
                raise Sa2Error("SA2: NEXT ohne LOOP")
            loop_count -= 1
            if loop_count > 0:
                pc = loop_start
            else:
                pc += 1
        elif op == 0x81:
            carry = v >> 31
            v = ((v << 1) | carry) & M32
            pc += 1
        elif op == 0x82:
            carry = v & 1
            v = (v >> 1) | (carry << 31)
            pc += 1
        elif op == 0x93:
            v = (v + int.from_bytes(script[pc + 1:pc + 5], "big")) & M32
            pc += 5
        elif op == 0x87:
            v ^= int.from_bytes(script[pc + 1:pc + 5], "big")
            pc += 5
        elif op == 0x4A:
            pc += 2 + (script[pc + 1] if carry == 0 else 0)
        elif op == 0x4C:
            return v
        else:
            raise Sa2Error(f"SA2: Befehl 0x{op:02X} bei {pc} nicht bestaetigt - Abbruch")
    raise Sa2Error("SA2: Skript ohne END")


# Referenzen fuer den Selbsttest ------------------------------------------------

def ref_4mv(seed):
    """Nachbau der 4MV-Bootloader-Routine 0x1612 (68k), unabhaengig vom Skript."""
    k = seed & M32
    for _ in range(5):
        k = (k + 0x02E1423A) & M32
        k = ((k << 2) | (k >> 30)) & M32
        k ^= 0x34611200
        k = ((k << 1) | (k >> 31)) & M32
        if k & 1:
            k = ((k >> 1) | (k << 31)) & M32
            k ^= 0x06A3F203
        k ^= 0x0A456428
    return k


def ref_me7(seed):
    """compute_key aus med7diag (NefMoto, Index 0x3F)."""
    k = seed & M32
    for _ in range(5):
        if k & 0x80000000:
            k = ((k << 1) & M32) | 1
            k ^= 0x5FBD5DBD
        else:
            k = (k << 1) & M32
    return k


SA2_4MV = bytes.fromhex("680593 02e1423a 8181 87 34611200 81 4a06 82 87 06a3f203 87 0a456428 49 4c".replace(" ", ""))
SA2_ME7 = bytes.fromhex("6805 81 4a05 87 5fbd5dbd 49 4c".replace(" ", ""))
