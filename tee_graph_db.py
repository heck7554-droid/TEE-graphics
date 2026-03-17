"""
tee_graph_db.py
---------------
Builds and seeds the TEE knowledge graph in SQLite.
Run once to create the database:

    python tee_graph_db.py

Then import `query_*` functions into your Flask app:

    from tee_graph_db import get_db, views_for_structure, structures_for_view

Schema (property graph pattern in SQLite):
  nodes  (id TEXT PK, label TEXT, type TEXT, properties JSON)
  edges  (id INTEGER PK, source TEXT, target TEXT, rel TEXT, properties JSON)

Relationship types:
  VISUALIZES        view  -> structure
  COMPLEMENTS       view  <-> view  (bidirectional complementary pair)
  SHARES_STRUCTURE  view  <-> view  (derived: share >= 1 common structure)
"""

import sqlite3
import json
import os
from contextlib import contextmanager

DB_PATH = os.environ.get("TEE_DB_PATH", "tee_graph.db")

# ─── Raw data ────────────────────────────────────────────────────────────────

ZONE_META = {
    "UE":  {"label": "Upper Esophageal",   "depth_cm": "20-25"},
    "ME":  {"label": "Mid-Esophageal",     "depth_cm": "30-35"},
    "TG":  {"label": "Transgastric",       "depth_cm": "40-45"},
    "DTG": {"label": "Deep Transgastric",  "depth_cm": "45-50"},
}

STRUCTURES = [
    {"id": "s-lv",   "label": "LV",              "category": "chamber"},
    {"id": "s-rv",   "label": "RV",              "category": "chamber"},
    {"id": "s-la",   "label": "LA",              "category": "chamber"},
    {"id": "s-ra",   "label": "RA",              "category": "chamber"},
    {"id": "s-laa",  "label": "LAA",             "category": "chamber"},
    {"id": "s-mv",   "label": "Mitral Valve",    "category": "valve"},
    {"id": "s-av",   "label": "Aortic Valve",    "category": "valve"},
    {"id": "s-tv",   "label": "Tricuspid Valve", "category": "valve"},
    {"id": "s-pv",   "label": "Pulmonic Valve",  "category": "valve"},
    {"id": "s-lvot", "label": "LVOT",            "category": "structure"},
    {"id": "s-pm",   "label": "Papillary Mm.",   "category": "structure"},
    {"id": "s-ao",   "label": "Aorta",           "category": "vessel"},
    {"id": "s-pa",   "label": "Pulmonary Artery","category": "vessel"},
    {"id": "s-svc",  "label": "SVC / IVC",       "category": "vessel"},
    {"id": "s-ias",  "label": "IAS",             "category": "septum"},
    {"id": "s-ivs",  "label": "IVS",             "category": "septum"},
]

VIEWS = [
    {
        "id": "ue-arch-lax", "zone": "UE", "name": "Aortic Arch LAX",
        "angle": "0", "depth": "20-25", "doppler_optimized": False,
        "structures_visualized": ["Aortic arch", "Innominate artery", "Left carotid artery",
                                   "Left subclavian artery", "Descending aorta origin"],
        "clinical_use": ("Atherosclerosis burden grading, aortic dissection flap identification, "
                         "IABP/cannula placement confirmation, arch aneurysm measurement"),
        "coronary_territory": None,
        "struct_links": ["s-ao"],
    },
    {
        "id": "ue-arch-sax", "zone": "UE", "name": "Aortic Arch SAX",
        "angle": "90", "depth": "20-25", "doppler_optimized": False,
        "structures_visualized": ["Aortic arch (cross-section)", "Main pulmonary artery",
                                   "Left pulmonary artery"],
        "clinical_use": ("Arch diameter measurement, atheroma grading (Katz classification), "
                         "PFO bubble study"),
        "coronary_territory": None,
        "struct_links": ["s-ao", "s-pa"],
    },
    {
        "id": "me-4c", "zone": "ME", "name": "Four Chamber",
        "angle": "0-20", "depth": "30-35", "doppler_optimized": False,
        "structures_visualized": ["LA", "RA", "LV", "RV", "Mitral valve", "Tricuspid valve",
                                   "IAS", "IVS", "LAA"],
        "clinical_use": ("Global biventricular function, RWMA (LAD/RCA territories), MV and TV "
                         "pathology, ASD/PFO, IAS aneurysm, cardiac tamponade assessment"),
        "coronary_territory": "LAD, RCA",
        "struct_links": ["s-lv", "s-rv", "s-la", "s-ra", "s-mv", "s-tv", "s-ias", "s-ivs", "s-laa"],
    },
    {
        "id": "me-comm", "zone": "ME", "name": "Mitral Commissural",
        "angle": "60", "depth": "30-35", "doppler_optimized": False,
        "structures_visualized": ["MV A1/A2/A3 scallops", "MV P1/P2/P3 scallops",
                                   "Anterolateral commissure", "Posteromedial commissure", "LV", "LA"],
        "clinical_use": ("Scallop-specific MR jet origin, MVP segment identification, SAM, "
                         "commissural fusion in MS, TEER/repair planning"),
        "coronary_territory": None,
        "struct_links": ["s-mv", "s-lv", "s-la"],
    },
    {
        "id": "me-2c", "zone": "ME", "name": "Two Chamber",
        "angle": "90", "depth": "30-35", "doppler_optimized": False,
        "structures_visualized": ["LV", "LA", "Mitral valve", "LAA",
                                   "LV anterior wall", "LV inferior wall", "LV apex"],
        "clinical_use": ("LV inferior/anterior RWMA (RCA/LAD), LAA thrombus exclusion, "
                         "biplane LVEF calculation with ME LAX"),
        "coronary_territory": "RCA, LAD",
        "struct_links": ["s-lv", "s-la", "s-mv", "s-laa"],
    },
    {
        "id": "me-lax", "zone": "ME", "name": "Long Axis",
        "angle": "120-135", "depth": "30-35", "doppler_optimized": False,
        "structures_visualized": ["LV", "LA", "LVOT", "Aortic valve",
                                   "Aortic root", "Mitral valve"],
        "clinical_use": ("LVOT diameter (TAVR sizing), AV morphology, MV SAM, "
                         "LVOTO gradient, aortic root dimensions, posterior MV leaflet motion"),
        "coronary_territory": None,
        "struct_links": ["s-lv", "s-la", "s-lvot", "s-av", "s-ao", "s-mv"],
    },
    {
        "id": "me-av-sax", "zone": "ME", "name": "AV Short Axis",
        "angle": "30-60", "depth": "30-35", "doppler_optimized": False,
        "structures_visualized": ["AV NCC/LCC/RCC leaflets", "RVOT", "Tricuspid valve",
                                   "Main pulmonary artery", "IAS", "Coronary ostia"],
        "clinical_use": ("AV leaflet morphology (bicuspid vs tricuspid), planimetric AVA in AS, "
                         "AV vegetation, RVOT obstruction, coronary anatomy"),
        "coronary_territory": None,
        "struct_links": ["s-av", "s-rv", "s-tv", "s-pa", "s-ias"],
    },
    {
        "id": "me-av-lax", "zone": "ME", "name": "AV Long Axis",
        "angle": "120-160", "depth": "30-35", "doppler_optimized": False,
        "structures_visualized": ["Aortic valve", "LVOT", "Sinuses of Valsalva",
                                   "Sinotubular junction", "Ascending aorta", "LA"],
        "clinical_use": ("Aortic root/annulus measurement (TAVR), AR severity (EROA, vena contracta), "
                         "LVOTO, aortic dissection, annular Ca++ for TAVR"),
        "coronary_territory": None,
        "struct_links": ["s-av", "s-lvot", "s-ao", "s-la"],
    },
    {
        "id": "me-bicaval", "zone": "ME", "name": "Bicaval",
        "angle": "80-110", "depth": "30-35", "doppler_optimized": False,
        "structures_visualized": ["RA", "LA", "SVC", "IVC", "IAS",
                                   "Eustachian valve", "Coronary sinus ostium", "RAA"],
        "clinical_use": ("ASD secundum sizing/rim assessment, PFO/bubble study, IVC and SVC cannula "
                         "positioning, IAS aneurysm, RA mass or thrombus"),
        "coronary_territory": None,
        "struct_links": ["s-ra", "s-la", "s-svc", "s-ias"],
    },
    {
        "id": "me-rv-io", "zone": "ME", "name": "RV Inflow-Outflow",
        "angle": "60-90", "depth": "30-35", "doppler_optimized": True,
        "structures_visualized": ["RV", "RA", "Tricuspid valve", "RVOT",
                                   "Pulmonic valve", "Main pulmonary artery", "IAS"],
        "clinical_use": ("TV pathology, TR severity, RVOT/PV stenosis, pulmonary HTN, "
                         "RV systolic function, RV mass or thrombus"),
        "coronary_territory": None,
        "struct_links": ["s-rv", "s-ra", "s-tv", "s-pv", "s-pa", "s-ias"],
    },
    {
        "id": "me-ao-sax", "zone": "ME", "name": "Ascending Aorta SAX",
        "angle": "0", "depth": "25-30", "doppler_optimized": False,
        "structures_visualized": ["Ascending aorta", "Superior vena cava",
                                   "Main pulmonary artery", "Right pulmonary artery"],
        "clinical_use": ("Ascending aorta dissection/sizing, PA dilation (pulmonary HTN), "
                         "aortic cannula visualization, RPA thrombus"),
        "coronary_territory": None,
        "struct_links": ["s-ao", "s-svc", "s-pa"],
    },
    {
        "id": "me-ao-lax", "zone": "ME", "name": "Ascending Aorta LAX",
        "angle": "90-110", "depth": "25-30", "doppler_optimized": False,
        "structures_visualized": ["Ascending aorta", "Right pulmonary artery (cross-section)"],
        "clinical_use": ("Aortic dissection flap confirmation, ascending aorta length, "
                         "cannula tip position"),
        "coronary_territory": None,
        "struct_links": ["s-ao", "s-pa"],
    },
    {
        "id": "tg-basal-sax", "zone": "TG", "name": "Basal Short Axis",
        "angle": "0", "depth": "40-45", "doppler_optimized": False,
        "structures_visualized": ["MV A1/A2/A3", "MV P1/P2/P3", "LV basal segments",
                                   "Chordae tendineae", "AL commissure", "PM commissure"],
        "clinical_use": ("MV planimetry (MVA in MS), prolapse segment identification from below, "
                         "commissural fusion, TEER clip positioning"),
        "coronary_territory": None,
        "struct_links": ["s-mv", "s-lv", "s-pm"],
    },
    {
        "id": "tg-mid-sax", "zone": "TG", "name": "Mid Short Axis",
        "angle": "0", "depth": "40-45", "doppler_optimized": False,
        "structures_visualized": ["LV all 6 mid segments", "RV crescent",
                                   "Anterolateral papillary muscle",
                                   "Posteromedial papillary muscle", "IVS"],
        "clinical_use": ("RWMA by coronary territory (LAD/RCA/Cx), LV EF estimation, "
                         "papillary muscle ischemia or rupture"),
        "coronary_territory": "LAD, RCA, LCx",
        "struct_links": ["s-lv", "s-rv", "s-pm", "s-ivs"],
    },
    {
        "id": "tg-rv-basal", "zone": "TG", "name": "RV Basal",
        "angle": "0", "depth": "40-45", "doppler_optimized": False,
        "structures_visualized": ["RV body", "TV apparatus", "RV free wall",
                                   "IVS", "Moderator band"],
        "clinical_use": ("RV free wall hypokinesis, TV subvalvular apparatus, "
                         "RVAD inflow cannula position"),
        "coronary_territory": "RCA",
        "struct_links": ["s-rv", "s-tv", "s-ivs"],
    },
    {
        "id": "tg-2c", "zone": "TG", "name": "TG Two Chamber",
        "angle": "90", "depth": "40-45", "doppler_optimized": False,
        "structures_visualized": ["LV", "LA", "Mitral valve", "Papillary muscles",
                                   "Chordae tendineae", "LV apex"],
        "clinical_use": ("LV systolic function, MV subvalvular apparatus integrity, "
                         "apical thrombus, IABP tip position"),
        "coronary_territory": None,
        "struct_links": ["s-lv", "s-la", "s-mv", "s-pm"],
    },
    {
        "id": "tg-lax", "zone": "TG", "name": "TG Long Axis",
        "angle": "90-120", "depth": "40-45", "doppler_optimized": True,
        "structures_visualized": ["LV", "LVOT", "Aortic valve", "Ascending aorta",
                                   "LV apex", "Papillary muscles"],
        "clinical_use": ("Optimal CW Doppler for LVOT/AV in AS, LVOT VTI for SV/CO, "
                         "LVOTO gradient, peak aortic velocity"),
        "coronary_territory": None,
        "struct_links": ["s-lv", "s-lvot", "s-av", "s-ao", "s-pm"],
    },
    {
        "id": "tg-rv-inflow", "zone": "TG", "name": "RV Inflow",
        "angle": "100-120", "depth": "40-45", "doppler_optimized": True,
        "structures_visualized": ["RV", "RA", "Tricuspid valve",
                                   "Papillary muscles", "Chordae tendineae"],
        "clinical_use": ("TV CW Doppler alignment for RVSP via TR peak velocity, TV pathology, "
                         "RV diastolic function, RVAD inflow assessment"),
        "coronary_territory": None,
        "struct_links": ["s-rv", "s-ra", "s-tv", "s-pm"],
    },
    {
        "id": "dtg-lax", "zone": "DTG", "name": "DTG Five Chamber",
        "angle": "0-20", "depth": "45-50", "doppler_optimized": True,
        "structures_visualized": ["LV apex", "LV", "LVOT", "Aortic valve",
                                   "Ascending aorta", "RV anterior"],
        "clinical_use": ("Best CW Doppler window for peak aortic velocity and LVOT VTI "
                         "(true parallel alignment through apex). Most accurate AS hemodynamics, "
                         "LVOTO quantification"),
        "coronary_territory": None,
        "struct_links": ["s-lv", "s-lvot", "s-av", "s-ao", "s-rv"],
    },
]

# Bidirectional complementary pairs (clinical rationale encoded)
COMPLEMENT_PAIRS = [
    ("me-lax",      "tg-lax",       "Both show LVOT/AV; TG LAX gives superior CW Doppler alignment"),
    ("tg-lax",      "dtg-lax",      "DTG LAX gives true parallel CW Doppler; TG LAX provides structural detail"),
    ("me-4c",       "me-2c",        "Biplane LVEF: combine 4-Ch and 2-Ch for modified Simpson method"),
    ("me-2c",       "me-lax",       "Triplane LV function assessment"),
    ("me-av-sax",   "me-av-lax",    "Complete AV characterization: morphology (SAX) + hemodynamics (LAX)"),
    ("me-comm",     "tg-basal-sax", "MV scallop ID from above (ME) vs below (TG); triangulate for repair"),
    ("ue-arch-lax", "ue-arch-sax",  "Arch anatomy in two orthogonal planes"),
    ("me-ao-sax",   "me-ao-lax",    "Ascending aorta in two orthogonal planes"),
    ("tg-mid-sax",  "tg-basal-sax", "Sequential SAX stack for complete LV RWMA survey"),
    ("me-4c",       "me-bicaval",   "IAS best evaluated combining both; ASD sizing and rims"),
    ("me-rv-io",    "tg-rv-inflow", "Complete RV/TV assessment: anatomy (ME) + Doppler alignment (TG)"),
    ("tg-2c",       "tg-lax",       "TG orthogonal planes for subvalvular apparatus and apex"),
]


# ─── Database setup ───────────────────────────────────────────────────────────

def get_db(path: str = DB_PATH) -> sqlite3.Connection:
    """Return a database connection with row_factory set."""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def db_conn(path: str = DB_PATH):
    conn = get_db(path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def build_schema(conn: sqlite3.Connection):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS nodes (
            id          TEXT PRIMARY KEY,
            label       TEXT NOT NULL,
            type        TEXT NOT NULL CHECK(type IN ('view','structure','zone')),
            properties  TEXT NOT NULL DEFAULT '{}'
        );

        CREATE TABLE IF NOT EXISTS edges (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            source      TEXT NOT NULL REFERENCES nodes(id),
            target      TEXT NOT NULL REFERENCES nodes(id),
            rel         TEXT NOT NULL,
            properties  TEXT NOT NULL DEFAULT '{}'
        );

        CREATE INDEX IF NOT EXISTS idx_edges_source ON edges(source);
        CREATE INDEX IF NOT EXISTS idx_edges_target ON edges(target);
        CREATE INDEX IF NOT EXISTS idx_edges_rel    ON edges(rel);
        CREATE INDEX IF NOT EXISTS idx_nodes_type   ON nodes(type);
    """)


def seed(conn: sqlite3.Connection):
    # Zone nodes
    for zone_id, meta in ZONE_META.items():
        conn.execute(
            "INSERT OR REPLACE INTO nodes VALUES (?,?,?,?)",
            (f"zone-{zone_id}", meta["label"], "zone", json.dumps(meta))
        )

    # Structure nodes
    for s in STRUCTURES:
        props = {"category": s["category"]}
        conn.execute(
            "INSERT OR REPLACE INTO nodes VALUES (?,?,?,?)",
            (s["id"], s["label"], "structure", json.dumps(props))
        )

    # View nodes + VISUALIZES edges + BELONGS_TO_ZONE edges
    for v in VIEWS:
        props = {
            "zone":                  v["zone"],
            "angle":                 v["angle"],
            "depth":                 v["depth"],
            "doppler_optimized":     v["doppler_optimized"],
            "structures_visualized": v["structures_visualized"],
            "clinical_use":          v["clinical_use"],
            "coronary_territory":    v["coronary_territory"],
        }
        conn.execute(
            "INSERT OR REPLACE INTO nodes VALUES (?,?,?,?)",
            (v["id"], v["name"], "view", json.dumps(props))
        )
        # BELONGS_TO_ZONE
        conn.execute(
            "INSERT INTO edges (source,target,rel,properties) VALUES (?,?,?,?)",
            (v["id"], f"zone-{v['zone']}", "BELONGS_TO_ZONE", "{}")
        )
        # VISUALIZES structure
        for sid in v["struct_links"]:
            conn.execute(
                "INSERT INTO edges (source,target,rel,properties) VALUES (?,?,?,?)",
                (v["id"], sid, "VISUALIZES", "{}")
            )

    # COMPLEMENTS edges (bidirectional)
    for a, b, rationale in COMPLEMENT_PAIRS:
        props = json.dumps({"rationale": rationale})
        conn.execute(
            "INSERT INTO edges (source,target,rel,properties) VALUES (?,?,?,?)",
            (a, b, "COMPLEMENTS", props)
        )
        conn.execute(
            "INSERT INTO edges (source,target,rel,properties) VALUES (?,?,?,?)",
            (b, a, "COMPLEMENTS", props)
        )

    # SHARES_STRUCTURE edges (derived — views sharing >= 2 structures)
    view_structs = {v["id"]: set(v["struct_links"]) for v in VIEWS}
    pairs_done = set()
    for va in VIEWS:
        for vb in VIEWS:
            if va["id"] >= vb["id"]:
                continue
            shared = view_structs[va["id"]] & view_structs[vb["id"]]
            if len(shared) >= 2:
                key = (va["id"], vb["id"])
                if key not in pairs_done:
                    pairs_done.add(key)
                    props = json.dumps({"shared_structures": list(shared), "count": len(shared)})
                    conn.execute(
                        "INSERT INTO edges (source,target,rel,properties) VALUES (?,?,?,?)",
                        (va["id"], vb["id"], "SHARES_STRUCTURE", props)
                    )
                    conn.execute(
                        "INSERT INTO edges (source,target,rel,properties) VALUES (?,?,?,?)",
                        (vb["id"], va["id"], "SHARES_STRUCTURE", props)
                    )


# ─── Query helpers ────────────────────────────────────────────────────────────

def views_for_structure(structure_label_or_id: str,
                        doppler_only: bool = False,
                        zone: str = None,
                        db_path: str = DB_PATH) -> list[dict]:
    """
    Return all views that visualize a given structure.

    Args:
        structure_label_or_id: e.g. 'LV', 'Mitral Valve', or 's-mv'
        doppler_only: if True, only return doppler-optimized views
        zone: optionally filter by zone ('UE','ME','TG','DTG')

    Returns:
        List of dicts with view details, sorted by depth then angle.

    Example:
        views = views_for_structure('Aortic Valve')
        views = views_for_structure('s-av', doppler_only=True)
        views = views_for_structure('LV', zone='TG')
    """
    with db_conn(db_path) as conn:
        rows = conn.execute("""
            SELECT n.id, n.label, n.properties
            FROM nodes n
            JOIN edges e ON e.source = n.id
            JOIN nodes s ON s.id = e.target
            WHERE e.rel = 'VISUALIZES'
              AND (s.id = :q OR s.label = :q OR LOWER(s.label) = LOWER(:q))
            ORDER BY n.id
        """, {"q": structure_label_or_id}).fetchall()

        results = []
        for row in rows:
            props = json.loads(row["properties"])
            if doppler_only and not props.get("doppler_optimized"):
                continue
            if zone and props.get("zone") != zone:
                continue
            results.append({
                "id":              row["id"],
                "name":            row["label"],
                "zone":            props.get("zone"),
                "angle":           props.get("angle"),
                "depth":           props.get("depth"),
                "doppler":         props.get("doppler_optimized"),
                "clinical_use":    props.get("clinical_use"),
                "coronary":        props.get("coronary_territory"),
            })
        return results


def structures_for_view(view_id_or_name: str,
                        db_path: str = DB_PATH) -> list[dict]:
    """
    Return all structures visualized by a given view.

    Example:
        structs = structures_for_view('me-4c')
        structs = structures_for_view('Four Chamber')
    """
    with db_conn(db_path) as conn:
        rows = conn.execute("""
            SELECT s.id, s.label, s.properties
            FROM nodes s
            JOIN edges e ON e.target = s.id
            JOIN nodes v ON v.id = e.source
            WHERE e.rel = 'VISUALIZES'
              AND s.type = 'structure'
              AND (v.id = :q OR v.label = :q OR LOWER(v.label) = LOWER(:q))
            ORDER BY s.label
        """, {"q": view_id_or_name}).fetchall()

        return [
            {
                "id":       row["id"],
                "label":    row["label"],
                "category": json.loads(row["properties"]).get("category"),
            }
            for row in rows
        ]


def complementary_views(view_id: str,
                        db_path: str = DB_PATH) -> list[dict]:
    """
    Return views that complement a given view with clinical rationale.

    Example:
        pairs = complementary_views('me-lax')
    """
    with db_conn(db_path) as conn:
        rows = conn.execute("""
            SELECT n.id, n.label, n.properties, e.properties AS edge_props
            FROM nodes n
            JOIN edges e ON e.target = n.id
            WHERE e.source = :vid AND e.rel = 'COMPLEMENTS'
        """, {"vid": view_id}).fetchall()

        return [
            {
                "id":        row["id"],
                "name":      row["label"],
                "rationale": json.loads(row["edge_props"]).get("rationale"),
                "zone":      json.loads(row["properties"]).get("zone"),
                "depth":     json.loads(row["properties"]).get("depth"),
            }
            for row in rows
        ]


def views_sharing_structures(view_id: str,
                             min_shared: int = 2,
                             db_path: str = DB_PATH) -> list[dict]:
    """
    Return views that share >= min_shared structures with the given view.

    Example:
        similar = views_sharing_structures('me-4c', min_shared=3)
    """
    with db_conn(db_path) as conn:
        rows = conn.execute("""
            SELECT n.id, n.label, n.properties, e.properties AS edge_props
            FROM nodes n
            JOIN edges e ON e.target = n.id
            WHERE e.source = :vid AND e.rel = 'SHARES_STRUCTURE'
              AND json_extract(e.properties,'$.count') >= :min
            ORDER BY json_extract(e.properties,'$.count') DESC
        """, {"vid": view_id, "min": min_shared}).fetchall()

        return [
            {
                "id":               row["id"],
                "name":             row["label"],
                "shared_count":     json.loads(row["edge_props"]).get("count"),
                "shared_structures": json.loads(row["edge_props"]).get("shared_structures"),
                "zone":             json.loads(row["properties"]).get("zone"),
            }
            for row in rows
        ]


def views_by_zone(zone: str, db_path: str = DB_PATH) -> list[dict]:
    """
    Return all views in a zone, ordered by angle.

    Example:
        tg_views = views_by_zone('TG')
    """
    with db_conn(db_path) as conn:
        rows = conn.execute("""
            SELECT n.id, n.label, n.properties
            FROM nodes n
            WHERE n.type = 'view'
              AND json_extract(n.properties,'$.zone') = ?
            ORDER BY CAST(json_extract(n.properties,'$.angle') AS REAL)
        """, (zone,)).fetchall()

        return [
            {
                "id":      row["id"],
                "name":    row["label"],
                **{k: v for k, v in json.loads(row["properties"]).items()
                   if k != "structures_visualized"},
            }
            for row in rows
        ]


def doppler_views(db_path: str = DB_PATH) -> list[dict]:
    """Return all Doppler-optimized views with clinical Doppler use."""
    with db_conn(db_path) as conn:
        rows = conn.execute("""
            SELECT id, label, properties
            FROM nodes
            WHERE type = 'view'
              AND json_extract(properties,'$.doppler_optimized') = 1
            ORDER BY json_extract(properties,'$.depth')
        """).fetchall()

        return [
            {"id": r["id"], "name": r["label"],
             "zone": json.loads(r["properties"])["zone"],
             "depth": json.loads(r["properties"])["depth"],
             "angle": json.loads(r["properties"])["angle"],
             "clinical_use": json.loads(r["properties"])["clinical_use"]}
            for r in rows
        ]


def graph_stats(db_path: str = DB_PATH) -> dict:
    """Return summary statistics about the graph."""
    with db_conn(db_path) as conn:
        node_counts = {
            row["type"]: row["cnt"]
            for row in conn.execute(
                "SELECT type, COUNT(*) cnt FROM nodes GROUP BY type"
            ).fetchall()
        }
        edge_counts = {
            row["rel"]: row["cnt"]
            for row in conn.execute(
                "SELECT rel, COUNT(*) cnt FROM edges GROUP BY rel"
            ).fetchall()
        }
        return {
            "nodes": node_counts,
            "edges": edge_counts,
            "total_nodes": sum(node_counts.values()),
            "total_edges": sum(edge_counts.values()),
        }


# ─── CLI ─────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys

    path = sys.argv[1] if len(sys.argv) > 1 else DB_PATH
    print(f"Building TEE graph database → {path}")

    with db_conn(path) as conn:
        build_schema(conn)
        seed(conn)

    with db_conn(path) as conn:
        stats = graph_stats(path)
        print(f"\n✓ Graph built successfully")
        print(f"  Nodes : {stats['total_nodes']}  {stats['nodes']}")
        print(f"  Edges : {stats['total_edges']}  {stats['edges']}")

    # Quick smoke tests
    print("\n── Sample queries ──────────────────────────────────────────")

    lv_views = views_for_structure("LV")
    print(f"\nviews_for_structure('LV') → {len(lv_views)} views:")
    for v in lv_views:
        print(f"  [{v['zone']}] {v['name']}  {v['depth']} cm  {'◈ Doppler' if v['doppler'] else ''}")

    av_doppler = views_for_structure("Aortic Valve", doppler_only=True)
    print(f"\nviews_for_structure('Aortic Valve', doppler_only=True) → {len(av_doppler)} views:")
    for v in av_doppler:
        print(f"  [{v['zone']}] {v['name']}")

    mv_tg = views_for_structure("Mitral Valve", zone="TG")
    print(f"\nviews_for_structure('Mitral Valve', zone='TG') → {len(mv_tg)} views:")
    for v in mv_tg:
        print(f"  {v['name']}")

    comps = complementary_views("me-lax")
    print(f"\ncomplementary_views('me-lax') → {len(comps)} views:")
    for v in comps:
        print(f"  {v['name']}  — {v['rationale'][:60]}...")

    print("\n── Done ─────────────────────────────────────────────────────")
