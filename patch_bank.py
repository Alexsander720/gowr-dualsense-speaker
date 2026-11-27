"""God of War Ragnarök (PC) — DualSense Controller Speaker Enabler & Soundbank Patcher.

Fixes two bugs in the PC port that left the DualSense controller speaker silent
(except for the volume slider tick), and optionally restores developer-disabled
sounds and adds a subtle, clipping-free HUD/Raven audio pack.

What this patcher modifies (all changes are reversible via *.sbp.orig backups):
  1) init.sbp (always applied):
     - AudioDevice Controller_Speaker (1334442663): plugin 0x00B30007 (PS5) -> 0x00AE0007 (Windows System)
     - Bus spk_top (1541959897): device reference System -> Controller_Speaker
     - Bus Controller_Speaker (1334442663): uChannelConfig -> 2.0 Stereo (0x00003102),
       preventing 5.1/3D surround bleed into DualSense channels 3-4 (haptics).
  2) Forgotten developer sounds (default mode; skipped with --native-strict):
     Nodes that already point to Controller_Speaker AuxBuses in the shipped banks
     but had their bOverrideUserAuxSends flag cleared:
     - glb_perm.sbp: Hacksilver pickup + Kratos low-health pulse loop
     - */vo_helios_dlc.sbp (all language folders): 2 forgotten Helios Valhalla lines
  3) Curated HUD & Odin's Ravens pack (opt-in via --extra):
     Gentle -7..-9.5 dB User-Defined Aux Sends to Pad_UI_HUD_Aux / Pad_SFX_Aux
     (calibrated to match native wolf-sled peaks without speaker clipping):
     - glb_perm.sbp: runic/relic/rage ready, arrow switch, block burst, revive,
       health/rage stones, Rare/Epic/Legendary loot, compass pin
     - atreus_shared.sbp: sonic/hex arrow switch and parry counter
     - loot_odins_ravens.sbp: Odin's Raven shatter

Usage:
    python patch_bank.py                 # Native + developer-forgotten sounds (recommended default)
    python patch_bank.py --extra         # Native + forgotten + curated HUD & Ravens pack
    python patch_bank.py --native-strict # Only init.sbp (100% pure PS5-active banks)
    python patch_bank.py --restore       # Restore all original .sbp files from .sbp.orig
    python patch_bank.py --check         # Inspect current patch status
    python patch_bank.py --game-dir "D:\\Games\\God of War Ragnarok"
"""
import argparse
import re
import shutil
import struct
import sys
import winreg
from collections import defaultdict
from pathlib import Path

try:
    import lz4.frame
except ImportError:
    sys.exit("Missing dependency 'lz4'. Install it with: pip install lz4")

STEAM_APPID = "2322010"
GAME_FOLDER_NAME = "God of War Ragnarok"
SOUNDBANKS_REL = Path("exec") / "wad" / "pc_le" / "soundbanks"
LZ4_MAGIC = b"\x04\x22\x4d\x18"

# Wwise 2021.1 (v140) object IDs from init.sbp
DEV_SYSTEM = 3859886410
DEV_SPEAKER = 1334442663
BUS_SPEAKER_TOP = 1541959897
BUS_SPEAKER = 1334442663

SINK_SYSTEM = 0x00AE0007
SINK_PAD = 0x00B30007
CH_CONFIG_STEREO = 0x00003102  # 2 ch, Standard (1), FL|FR (0x3)

# Native AuxBuses routed under Controller_Speaker
AUX_PAD_SPEAKER = 3968064502  # Aux_PadSpeaker (direct child of Controller_Speaker)
AUX_PAD_SFX = 3077853767      # Pad_SFX_Aux    (under Pad_SFX, HPF 30 Hz)
AUX_PAD_HUD = 492765392       # Pad_UI_HUD_Aux (under Pad_UI_HUD, HPF 40 Hz)

# Wwise v140 PropID base for UserAuxSendVolume0..3
PROP_USER_AUX_VOL_BASE = 0x13

# Developer-forgotten sounds (already have the target AuxBus in bank data, bOverrideUserAuxSends=0)
FORGOTTEN_GLB_PERM = [
    ("UX_HUD_Item_Notification_Hacksilver", AUX_PAD_HUD, -6.0),
    ("UX_Health_Kratos_Low_Health_LP",      AUX_PAD_HUD, -5.0),
]

FORGOTTEN_HELIOS = [
    ("vo_int9dlc_lvl_val_pmd_main_s325_011_heo", AUX_PAD_SPEAKER, -4.0),
    ("vo_int9dlc_lvl_val_pmd_main_s325_012_heo", AUX_PAD_SPEAKER, -4.0),
]

# Opt-in curated HUD + Odin's Ravens pack (--extra)
# Gains are kept at -7.0..-9.5 dB so peaks stay clean (~0.10-0.25) without DualSense speaker clipping.
EXTRA_EVENTS = {
    "glb_perm.sbp": [
        # Runic attacks, relic, companion, Spartan Rage
        ("ui_hud_player_runic_ready",                  AUX_PAD_HUD, -9.0),
        ("ui_hud_player_relic_ready",                  AUX_PAD_HUD, -8.5),
        ("ui_hud_player_companion_runic_ready",        AUX_PAD_HUD, -9.0),
        ("ui_hud_runic_revolver_ready",                AUX_PAD_HUD, -9.0),
        ("ui_hud_runic_revolver_all_ready",            AUX_PAD_HUD, -8.5),
        ("UX_HUD_Special_Cooldowns_Refresh",           AUX_PAD_HUD, -9.0),
        ("UX_Rage_Meter_Filled_01",                    AUX_PAD_HUD, -9.0),
        ("UX_Rage_Meter_Filled_02",                    AUX_PAD_HUD, -9.0),
        ("UX_Rage_Mode_Enter",                         AUX_PAD_HUD, -9.0),
        # Arrows and combat cues
        ("UX_HUD_Arrows_Switch_Type",                  AUX_PAD_HUD, -7.0),
        ("UX_HUD_Arrows_Son_Special_Ready",            AUX_PAD_HUD, -8.0),
        ("ui_hud_block_burst_kratos",                  AUX_PAD_HUD, -8.5),
        ("ui_hud_block_burst_atreus",                  AUX_PAD_HUD, -8.5),
        ("UX_Health_Kratos_Death_Save_Rise",           AUX_PAD_HUD, -8.0),
        ("UX_Health_Kratos_Death_Revived_STNG",        AUX_PAD_HUD, -8.5),
        # Loot pickups and compass pin
        ("lvl_gbl_ui_loot_energy_shard_blue_pickup",   AUX_PAD_HUD, -8.0),
        ("lvl_gbl_ui_loot_energy_shard_purple_pickup", AUX_PAD_HUD, -8.0),
        ("lvl_gbl_ui_loot_item_pickup",                AUX_PAD_HUD, -8.5),
        ("UX_HUD_Item_Notification_Rare",              AUX_PAD_HUD, -9.0),
        ("UX_HUD_Item_Notification_Epic",              AUX_PAD_HUD, -9.0),
        ("UX_HUD_Item_Notification_Legendary",         AUX_PAD_HUD, -9.5),
        ("ui_menu_map_compass_set",                    AUX_PAD_HUD, -8.0),
        ("ui_menu_map_compass_unset",                  AUX_PAD_HUD, -9.0),
    ],
    "loot_odins_ravens.sbp": [
        ("LOOT_Odins_Ravens_Explode",                  AUX_PAD_SFX, -8.0),
    ],
    "atreus_shared.sbp": [
        ("atr_wpn_bow_ammo_equip_hex",                 AUX_PAD_SFX, -7.5),
        ("atr_wpn_bow_ammo_equip_sonic",               AUX_PAD_SFX, -7.5),
        ("atr_wpn_bow_light_parrycounter_imp",         AUX_PAD_SFX, -8.0),
    ],
}


def find_steam_game_dir() -> Path | None:
    """Auto-detect God of War Ragnarök installation folder via Steam registry and libraryfolders.vdf."""
    steam_paths: list[Path] = []
    for root, subkey, val in [
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
    ]:
        try:
            with winreg.OpenKey(root, subkey) as k:
                p = Path(winreg.QueryValueEx(k, val)[0])
                if p.exists() and p not in steam_paths:
                    steam_paths.append(p)
        except OSError:
            continue

    libraries: list[Path] = []
    for sp in steam_paths:
        libraries.append(sp)
        vdf = sp / "steamapps" / "libraryfolders.vdf"
        if vdf.exists():
            txt = vdf.read_text(encoding="utf-8", errors="ignore")
            for m in re.finditer(r'"path"\s+"([^"]+)"', txt):
                lib = Path(m.group(1).replace("\\\\", "\\"))
                if lib.exists() and lib not in libraries:
                    libraries.append(lib)

    for lib in libraries:
        # Check manifest first for exact installdir
        acf = lib / "steamapps" / f"appmanifest_{STEAM_APPID}.acf"
        if acf.exists():
            txt = acf.read_text(encoding="utf-8", errors="ignore")
            m = re.search(r'"installdir"\s+"([^"]+)"', txt)
            if m:
                cand = lib / "steamapps" / "common" / m.group(1)
                if (cand / SOUNDBANKS_REL / "init.sbp").exists():
                    return cand
        cand = lib / "steamapps" / "common" / GAME_FOLDER_NAME
        if (cand / SOUNDBANKS_REL / "init.sbp").exists():
            return cand
    return None


def resolve_sbp_root(game_dir_arg: str | None) -> Path:
    if game_dir_arg:
        p = Path(game_dir_arg)
        if (p / "init.sbp").exists():
            return p
        cand = p / SOUNDBANKS_REL
        if (cand / "init.sbp").exists():
            return cand
        sys.exit(f"Could not find init.sbp under: {p}")

    found = find_steam_game_dir()
    if found:
        return found / SOUNDBANKS_REL

    sys.exit(
        "Could not auto-detect God of War Ragnarök via Steam.\n"
        'Pass the game folder explicitly: python patch_bank.py --game-dir "C:\\Path\\To\\God of War Ragnarok"'
    )


def wwise_id(s: str) -> int:
    """AK::SoundEngine::GetIDFromString — lowercase ASCII FNV-1 32-bit."""
    h = 0x811C9DC5
    for c in s.encode("utf-8"):
        h = (h * 0x01000193) & 0xFFFFFFFF
        h ^= c + 0x20 if 0x41 <= c <= 0x5A else c
    return h


def lz4_pack(data: bytes) -> bytes:
    out = lz4.frame.compress(
        data,
        block_size=lz4.frame.BLOCKSIZE_MAX64KB,
        block_linked=False,
        content_checksum=True,
        store_size=True,
    )
    assert lz4.frame.decompress(out) == data
    return out


def read_sbp(path: Path) -> tuple[bytes, bool]:
    raw = path.read_bytes()
    if raw[:4] == LZ4_MAGIC:
        return lz4.frame.decompress(raw), True
    return raw, False


def write_sbp(path: Path, data: bytes, compressed: bool) -> None:
    path.write_bytes(lz4_pack(data) if compressed else data)


def ensure_backup(path: Path) -> Path:
    bak = path.with_name(path.name + ".orig")
    if not bak.exists():
        shutil.copy2(path, bak)
    return bak


def split_sbp(data: bytes) -> tuple[bytearray, int, list[tuple[bytes, bytearray]]]:
    """Split an .sbp file into WTOC header, BKHD offset, and Wwise chunks [(tag, payload)]."""
    bkhd_off = data.index(b"BKHD")
    wtoc = bytearray(data[:bkhd_off])
    bnk_len = struct.unpack_from("<I", wtoc, 0xE4)[0]
    end = bkhd_off + bnk_len
    chunks = []
    pos = bkhd_off
    while pos < end:
        tag = data[pos:pos + 4]
        sz = struct.unpack_from("<I", data, pos + 4)[0]
        chunks.append((tag, bytearray(data[pos + 8:pos + 8 + sz])))
        pos += 8 + sz
    if pos != end:
        raise ValueError(f"Chunk boundary ({pos:#x}) mismatch vs WTOC.bnk_len ({end:#x})")
    return wtoc, bkhd_off, chunks


def rebuild_sbp(wtoc: bytearray, bkhd_off: int, chunks: list[tuple[bytes, bytearray]]) -> bytes:
    """Rebuild .sbp and update the three WTOC length fields + 16-byte alignment padding."""
    bnk = bytearray()
    for tag, payload in chunks:
        bnk += tag
        bnk += struct.pack("<I", len(payload))
        bnk += payload
    new_bnk_len = len(bnk)
    unaligned = bkhd_off + new_bnk_len
    pad = (-unaligned) & 0xF
    new_total = unaligned + pad
    payload_sz = new_total - 0xD0
    struct.pack_into("<I", wtoc, 0x14, payload_sz)
    struct.pack_into("<I", wtoc, 0x44, payload_sz)
    struct.pack_into("<I", wtoc, 0xE4, new_bnk_len)
    return bytes(wtoc) + bytes(bnk) + bytes(pad)


def parse_hirc_items(hirc_payload: bytes) -> list[list]:
    count = struct.unpack_from("<I", hirc_payload, 0)[0]
    pos = 4
    items = []
    for _ in range(count):
        t = hirc_payload[pos]
        sz, oid = struct.unpack_from("<II", hirc_payload, pos + 1)
        body = bytearray(hirc_payload[pos + 9:pos + 5 + sz])
        items.append([t, oid, body])
        pos += 5 + sz
    if pos != len(hirc_payload):
        raise ValueError(f"Incomplete HIRC parse: {pos} != {len(hirc_payload)}")
    return items


def rebuild_hirc_payload(items: list[list]) -> bytearray:
    out = bytearray(struct.pack("<I", len(items)))
    for t, oid, body in items:
        out.append(t)
        out += struct.pack("<II", 4 + len(body), oid)
        out += body
    return out


# ---------- Wwise v140 (2021.1) NodeBaseParams parser & AuxSend injector ----------

NODE_TYPES_WITH_BASE = {2, 5, 6, 7, 9}  # Sound, RanSeqCntr, SwitchCntr, ActorMixer, LayerCntr


def parse_node_base_offsets(t: int, body: bytes) -> dict:
    """Parse Wwise v140 NodeBaseParams byte offsets (verified against wwiser)."""
    p = 0
    if t == 2:  # CAkSound: AkBankSourceData
        plugin_id = struct.unpack_from("<I", body, p)[0]
        p += 14
        if (plugin_id & 0x0F) == 2:  # Source plugin
            psize = struct.unpack_from("<I", body, p)[0]
            p += 4 + psize
    elif t not in NODE_TYPES_WITH_BASE:
        raise ValueError(f"Unsupported HIRC type: {t}")

    # NodeInitialFxParams (v140)
    p += 1  # bIsOverrideParentFX
    num_fx = body[p]
    p += 1
    if num_fx > 0:
        p += 1 + num_fx * 7

    # NodeInitialMetadataParams (v140)
    p += 1  # bIsOverrideParentMetadata
    num_meta = body[p]
    p += 1
    if num_meta > 0:
        p += num_meta * 6

    p += 1  # bOverrideAttachmentParams
    override_bus, direct_parent = struct.unpack_from("<II", body, p)
    p += 8
    p += 1  # byBitVector

    # NodeInitialParams -> AkPropBundle
    props_off = p
    c_props = body[p]
    p += 1
    prop_ids = list(body[p:p + c_props])
    p += c_props
    prop_vals = [body[p + i * 4:p + (i + 1) * 4] for i in range(c_props)]
    p += c_props * 4
    props_end = p

    # RangedPropBundle
    c_ranged = body[p]
    p += 1
    p += c_ranged + c_ranged * 8

    # PositioningParams (v140)
    u_bits_pos = body[p]
    p += 1
    has_pos = (u_bits_pos & 0x01) != 0
    has_3d = ((u_bits_pos >> 1) & 0x01) != 0
    if has_pos and has_3d:
        p += 1
        e3d_pos_type = (u_bits_pos >> 5) & 0x03
        if e3d_pos_type != 0:
            p += 5
            n_verts = struct.unpack_from("<I", body, p)[0]
            p += 4 + n_verts * 16
            n_items = struct.unpack_from("<I", body, p)[0]
            p += 4 + n_items * 8 + n_items * 12

    # AuxParams (v140)
    aux_off = p
    aux_bits = body[p]
    p += 1
    has_aux = (aux_bits & 0x08) != 0
    aux_ids = list(struct.unpack_from("<4I", body, p)) if has_aux else [0, 0, 0, 0]
    if has_aux:
        p += 16
    aux_end = p

    return {
        "override_bus": override_bus,
        "direct_parent": direct_parent,
        "props_off": props_off,
        "props_end": props_end,
        "prop_ids": prop_ids,
        "prop_vals": prop_vals,
        "aux_off": aux_off,
        "aux_end": aux_end,
        "aux_bits": aux_bits,
        "aux_ids": aux_ids,
    }


def inject_aux_send(t: int, body: bytearray, aux_bus_id: int, vol_db: float) -> tuple[bytearray, str]:
    """Attach or enable a User-Defined Aux Send to aux_bus_id at vol_db while preserving existing sends."""
    info = parse_node_base_offsets(t, body)
    aux_bits = info["aux_bits"]
    aux_ids = list(info["aux_ids"])

    if aux_bus_id in aux_ids:
        slot = aux_ids.index(aux_bus_id)
        mode = "enabled" if (aux_bits & 0x04) == 0 else "updated"
    else:
        if 0 not in aux_ids:
            return body, "skipped_full"
        slot = aux_ids.index(0)
        aux_ids[slot] = aux_bus_id
        mode = "added"

    new_aux_bits = aux_bits | 0x0C  # bOverrideUserAuxSends (0x04) | bHasAux (0x08)
    new_aux_bytes = bytes([new_aux_bits]) + struct.pack("<4I", *aux_ids)

    # Keep PropIDs sorted in AkPropBundle
    vol_prop_id = PROP_USER_AUX_VOL_BASE + slot
    vol_bytes = struct.pack("<f", vol_db)
    props = dict(zip(info["prop_ids"], info["prop_vals"]))
    props[vol_prop_id] = vol_bytes
    sorted_ids = sorted(props.keys())
    new_props_bytes = bytes([len(sorted_ids)]) + bytes(sorted_ids) + b"".join(props[k] for k in sorted_ids)

    # Apply replacements from back to front so earlier offsets remain valid
    out = bytearray(body)
    out[info["aux_off"]:info["aux_end"]] = new_aux_bytes
    out[info["props_off"]:info["props_end"]] = new_props_bytes
    return out, mode


# ---------- init.sbp ----------

def locate_init_offsets(hirc_items: list[list]) -> tuple[list, list, list]:
    dev_item = top_item = spk_item = None
    for item in hirc_items:
        t, oid, _ = item
        if t == 21 and oid == DEV_SPEAKER:
            dev_item = item
        elif t == 8 and oid == BUS_SPEAKER_TOP:
            top_item = item
        elif t == 8 and oid == BUS_SPEAKER:
            spk_item = item
    if not (dev_item and top_item and spk_item):
        raise ValueError("Could not locate Controller_Speaker device or buses in init.sbp")
    return dev_item, top_item, spk_item


def bus_channel_config_offset(body: bytes, is_root: bool) -> int:
    """Compute byte offset of uChannelConfig inside CAkBus (Wwise v140)."""
    p = 4 + (4 if is_root else 0)  # OverrideBusId + (idDeviceShareset if root)
    c_props = body[p]
    p += 1 + c_props + 4 * c_props
    p += 1  # uBitsPositioning
    aux_bits = body[p]
    p += 1 + (16 if (aux_bits & 0x08) else 0) + 4  # AuxParams + reflectionsAuxBus
    p += 1 + 2  # byBitVector + u16MaxNumInstance
    return p


def init_state(path: Path) -> tuple[int, int, int]:
    raw, _ = read_sbp(path)
    _, _, chunks = split_sbp(raw)
    hirc = next(pl for tag, pl in chunks if tag == b"HIRC")
    items = parse_hirc_items(hirc)
    dev_item, top_item, spk_item = locate_init_offsets(items)
    plugin = struct.unpack_from("<I", dev_item[2], 0)[0]
    dev_ref = struct.unpack_from("<I", top_item[2], 4)[0]
    cc_off = bus_channel_config_offset(spk_item[2], is_root=False)
    ch_cfg = struct.unpack_from("<I", spk_item[2], cc_off)[0]
    return plugin, dev_ref, ch_cfg


def patch_init(sbp_root: Path) -> None:
    path = sbp_root / "init.sbp"
    bak = ensure_backup(path)
    raw, compressed = read_sbp(bak)
    wtoc, bkhd_off, chunks = split_sbp(raw)

    patched = False
    for idx, (tag, payload) in enumerate(chunks):
        if tag == b"HIRC":
            items = parse_hirc_items(payload)
            dev_item, top_item, spk_item = locate_init_offsets(items)
            struct.pack_into("<I", dev_item[2], 0, SINK_SYSTEM)
            struct.pack_into("<I", top_item[2], 4, DEV_SPEAKER)
            cc_off = bus_channel_config_offset(spk_item[2], is_root=False)
            struct.pack_into("<I", spk_item[2], cc_off, CH_CONFIG_STEREO)
            chunks[idx] = (tag, rebuild_hirc_payload(items))
            patched = True
            break

    if not patched:
        raise RuntimeError("init.sbp: HIRC chunk not found")
    write_sbp(path, rebuild_sbp(wtoc, bkhd_off, chunks), compressed)
    p, d, c = init_state(path)
    print(f"[init.sbp] OK: sink={p:#010x}, top->dev={d}, spk_ch={c:#010x} (2.0 Stereo)")


# ---------- Event -> Target node patcher ----------

def patch_soundbank(sbp_root: Path, rel_path: str, rules: list[tuple[str, int, float]]) -> dict:
    path = sbp_root / rel_path
    if not path.exists():
        return {"bank": rel_path, "missing": True}

    bak = ensure_backup(path)
    raw, compressed = read_sbp(bak)
    wtoc, bkhd_off, chunks = split_sbp(raw)

    hirc_idx = next(i for i, (tag, _) in enumerate(chunks) if tag == b"HIRC")
    items = parse_hirc_items(chunks[hirc_idx][1])
    by_id = {oid: item for item in items for oid in (item[1],)}

    # Build parent -> children tree to handle overriding descendants cleanly
    children: dict[int, list[int]] = defaultdict(list)
    for t, oid, body in items:
        if t in NODE_TYPES_WITH_BASE:
            parent = parse_node_base_offsets(t, body)["direct_parent"]
            if parent:
                children[parent].append(oid)

    stats = {"bank": rel_path, "events": 0, "nodes": 0, "desc_fixes": 0, "missing_events": []}
    target_nodes: dict[int, tuple[int, float]] = {}

    for ev_name, aux_bus, vol_db in rules:
        ev_item = by_id.get(wwise_id(ev_name))
        if not ev_item or ev_item[0] != 4:
            stats["missing_events"].append(ev_name)
            continue
        eb = ev_item[2]
        act_cnt = eb[0]
        act_ids = struct.unpack_from(f"<{act_cnt}I", eb, 1)
        found_any = False
        for aid in act_ids:
            act_item = by_id.get(aid)
            if not act_item or act_item[0] != 3:
                continue
            ab = act_item[2]
            if len(ab) < 6:
                continue
            act_type = struct.unpack_from("<H", ab, 0)[0]
            tgt_id = struct.unpack_from("<I", ab, 2)[0]
            if act_type != 0x0403:  # Play
                continue
            tgt_item = by_id.get(tgt_id)
            if not tgt_item or tgt_item[0] not in NODE_TYPES_WITH_BASE:
                continue
            found_any = True
            if tgt_id not in target_nodes or vol_db > target_nodes[tgt_id][1]:
                target_nodes[tgt_id] = (aux_bus, vol_db)
        if found_any:
            stats["events"] += 1
        else:
            stats["missing_events"].append(ev_name + " (no Play target)")

    # Patch target nodes and ensure descendants that override UserAuxSends also keep the speaker AuxBus
    patched_oids: set[int] = set()
    for tgt_id, (aux_bus, vol_db) in target_nodes.items():
        item = by_id[tgt_id]
        item[2], _ = inject_aux_send(item[0], item[2], aux_bus, vol_db)
        patched_oids.add(tgt_id)
        stats["nodes"] += 1

        stack = list(children.get(tgt_id, ()))
        while stack:
            cid = stack.pop()
            stack.extend(children.get(cid, ()))
            if cid in patched_oids or cid not in by_id:
                continue
            citem = by_id[cid]
            if citem[0] not in NODE_TYPES_WITH_BASE:
                continue
            cinfo = parse_node_base_offsets(citem[0], citem[2])
            if (cinfo["aux_bits"] & 0x04) != 0 or aux_bus in cinfo["aux_ids"]:
                citem[2], _ = inject_aux_send(citem[0], citem[2], aux_bus, vol_db)
                patched_oids.add(cid)
                stats["desc_fixes"] += 1

    chunks[hirc_idx] = (b"HIRC", rebuild_hirc_payload(items))
    write_sbp(path, rebuild_sbp(wtoc, bkhd_off, chunks), compressed)
    return stats


def helios_banks(sbp_root: Path) -> list[str]:
    return sorted(
        p.relative_to(sbp_root).as_posix()
        for p in sbp_root.glob("*/vo_helios_dlc.sbp")
    )


def managed_banks(sbp_root: Path, native_strict: bool, extra: bool) -> list[str]:
    banks = ["init.sbp"]
    if not native_strict:
        banks.append("glb_perm.sbp")
        banks.extend(helios_banks(sbp_root))
    if extra:
        for b in EXTRA_EVENTS:
            if b not in banks:
                banks.append(b)
    return banks


def do_restore(sbp_root: Path) -> None:
    restored = 0
    for bak in sorted(sbp_root.rglob("*.sbp.orig")):
        orig = bak.with_name(bak.name[:-5])
        shutil.copy2(bak, orig)
        restored += 1
        print(f"  restored {orig.relative_to(sbp_root).as_posix()}")
    print(f"Done: restored {restored} soundbank(s).")


def do_check(sbp_root: Path) -> None:
    print(f"Soundbanks directory: {sbp_root}")
    plugin, dev_ref, ch_cfg = init_state(sbp_root / "init.sbp")
    ok_init = (plugin, dev_ref, ch_cfg) == (SINK_SYSTEM, DEV_SPEAKER, CH_CONFIG_STEREO)
    print(
        f"init.sbp: sink={plugin:#010x}, top->dev={dev_ref}, spk_ch={ch_cfg:#010x} "
        f"({'PATCHED' if ok_init else 'ORIGINAL / INCOMPLETE'})"
    )
    baks = sorted(sbp_root.rglob("*.sbp.orig"))
    print(f"Backups (*.sbp.orig): {len(baks)}")
    for bak in baks:
        cur = bak.with_name(bak.name[:-5])
        same = cur.read_bytes() == bak.read_bytes()
        rel = cur.relative_to(sbp_root).as_posix()
        print(f"  {rel:38s}: {'original' if same else 'PATCHED'}")


def main() -> None:
    ap = argparse.ArgumentParser(description="God of War Ragnarök (PC) DualSense Controller Speaker Soundbank Patcher")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--extra", action="store_true",
                      help="Include curated HUD/runic/arrows/loot & Odin's Ravens pack (-7..-9.5 dB)")
    mode.add_argument("--native-strict", action="store_true",
                      help="Patch only init.sbp (100%% vanilla PS5-active banks, without the 4 forgotten dev sounds)")
    mode.add_argument("--restore", action="store_true",
                      help="Restore all original .sbp files from .sbp.orig backups")
    mode.add_argument("--check", action="store_true",
                      help="Show current patch status")
    ap.add_argument("--game-dir", type=str, default=None,
                    help="Path to God of War Ragnarok folder (auto-detected via Steam if omitted)")
    args = ap.parse_args()

    sbp_root = resolve_sbp_root(args.game_dir)

    if args.restore:
        do_restore(sbp_root)
        return
    if args.check:
        do_check(sbp_root)
        return

    print(f"Target soundbanks: {sbp_root}")
    active_banks = set(managed_banks(sbp_root, args.native_strict, args.extra))

    # Restore any previously patched bank that is excluded by the selected preset
    for bak in sorted(sbp_root.rglob("*.sbp.orig")):
        orig = bak.with_name(bak.name[:-5])
        rel = orig.relative_to(sbp_root).as_posix()
        if rel not in active_banks and orig.read_bytes() != bak.read_bytes():
            shutil.copy2(bak, orig)
            print(f"[{rel}] restored to original (excluded from selected preset)")

    patch_init(sbp_root)

    if args.native_strict:
        print("Mode: --native-strict (init.sbp only). Done.")
        return

    # 1. glb_perm.sbp (forgotten developer sounds + optional --extra HUD)
    glb_rules = list(FORGOTTEN_GLB_PERM)
    if args.extra:
        glb_rules.extend(EXTRA_EVENTS["glb_perm.sbp"])
    st = patch_soundbank(sbp_root, "glb_perm.sbp", glb_rules)
    print(f"[{st['bank']}] OK: events={st['events']}, nodes={st['nodes']}, descendants={st['desc_fixes']}"
          + (f", missing={st['missing_events']}" if st["missing_events"] else ""))

    # 2. All localized vo_helios_dlc.sbp (+2 forgotten Helios lines)
    h_count = 0
    for rel in helios_banks(sbp_root):
        st = patch_soundbank(sbp_root, rel, FORGOTTEN_HELIOS)
        if not st.get("missing"):
            h_count += 1
    print(f"[*/vo_helios_dlc.sbp] OK: updated {h_count} language banks (+2 forgotten Helios lines)")

    # 3. Optional curated extra banks
    if args.extra:
        for rel, rules in EXTRA_EVENTS.items():
            if rel == "glb_perm.sbp":
                continue
            st = patch_soundbank(sbp_root, rel, rules)
            print(
                f"[{st['bank']}] OK: events={st['events']}, nodes={st['nodes']}, descendants={st['desc_fixes']}"
                + (f", missing={st['missing_events']}" if st["missing_events"] else "")
            )
    print("Mode:", "--extra (native + forgotten + HUD & Ravens)" if args.extra else "default (native + forgotten)")


if __name__ == "__main__":
    main()
