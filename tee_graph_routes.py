"""
tee_graph_routes.py
-------------------
Flask Blueprint — drop into your existing app.

Register in your app factory:

    from tee_graph_routes import tee_graph_bp
    app.register_blueprint(tee_graph_bp)

Endpoints
---------
GET /tee/structures/<structure>
    All views that visualize <structure>.
    Query params:
      ?doppler=true      — doppler-optimized views only
      ?zone=TG           — filter by zone

GET /tee/views/<view_id>
    Full detail for one view + its structures + complementary views.

GET /tee/views/<view_id>/complements
    Complementary view pairs with clinical rationale.

GET /tee/views/<view_id>/similar
    Views sharing >= 2 structures.
    Query param: ?min_shared=3

GET /tee/zones/<zone>
    All views in a zone (UE, ME, TG, DTG).

GET /tee/doppler
    All Doppler-optimized views.

GET /tee/stats
    Graph statistics.
"""

from flask import Blueprint, jsonify, request, abort
from tee_graph_db import (
    views_for_structure,
    structures_for_view,
    complementary_views,
    views_sharing_structures,
    views_by_zone,
    doppler_views,
    graph_stats,
    DB_PATH,
)

tee_graph_bp = Blueprint("tee_graph", __name__, url_prefix="/tee")


def _err(msg: str, code: int = 400):
    return jsonify({"error": msg}), code


# ─── /tee/structures/<structure> ─────────────────────────────────────────────

@tee_graph_bp.get("/structures/<string:structure>")
def get_views_for_structure(structure: str):
    """
    GET /tee/structures/LV
    GET /tee/structures/Mitral+Valve?zone=TG
    GET /tee/structures/s-av?doppler=true
    """
    doppler_only = request.args.get("doppler", "").lower() in ("1", "true", "yes")
    zone         = request.args.get("zone", None)

    if zone and zone not in ("UE", "ME", "TG", "DTG"):
        return _err(f"Invalid zone '{zone}'. Must be one of: UE, ME, TG, DTG")

    views = views_for_structure(structure, doppler_only=doppler_only, zone=zone)

    if not views:
        return _err(f"No views found for structure '{structure}'", 404)

    return jsonify({
        "query":        structure,
        "filters":      {"doppler_only": doppler_only, "zone": zone},
        "count":        len(views),
        "views":        views,
    })


# ─── /tee/views/<view_id> ────────────────────────────────────────────────────

@tee_graph_bp.get("/views/<string:view_id>")
def get_view_detail(view_id: str):
    """
    GET /tee/views/me-4c
    Returns full view detail + structures + complements.
    """
    structs = structures_for_view(view_id)
    comps   = complementary_views(view_id)

    if not structs and not comps:
        return _err(f"View '{view_id}' not found", 404)

    return jsonify({
        "view_id":            view_id,
        "structures":         structs,
        "complementary_views": comps,
    })


# ─── /tee/views/<view_id>/complements ────────────────────────────────────────

@tee_graph_bp.get("/views/<string:view_id>/complements")
def get_complements(view_id: str):
    """
    GET /tee/views/me-lax/complements
    """
    comps = complementary_views(view_id)

    if not comps:
        return _err(f"No complements found for view '{view_id}'", 404)

    return jsonify({
        "view_id": view_id,
        "count":   len(comps),
        "complements": comps,
    })


# ─── /tee/views/<view_id>/similar ────────────────────────────────────────────

@tee_graph_bp.get("/views/<string:view_id>/similar")
def get_similar_views(view_id: str):
    """
    GET /tee/views/me-4c/similar
    GET /tee/views/me-4c/similar?min_shared=3
    """
    try:
        min_shared = int(request.args.get("min_shared", 2))
    except ValueError:
        return _err("min_shared must be an integer")

    similar = views_sharing_structures(view_id, min_shared=min_shared)

    return jsonify({
        "view_id":    view_id,
        "min_shared": min_shared,
        "count":      len(similar),
        "similar":    similar,
    })


# ─── /tee/zones/<zone> ───────────────────────────────────────────────────────

@tee_graph_bp.get("/zones/<string:zone>")
def get_zone_views(zone: str):
    """
    GET /tee/zones/TG
    """
    zone = zone.upper()
    if zone not in ("UE", "ME", "TG", "DTG"):
        return _err(f"Invalid zone '{zone}'. Must be one of: UE, ME, TG, DTG")

    views = views_by_zone(zone)
    return jsonify({"zone": zone, "count": len(views), "views": views})


# ─── /tee/doppler ────────────────────────────────────────────────────────────

@tee_graph_bp.get("/doppler")
def get_doppler_views():
    """
    GET /tee/doppler
    Returns all views optimized for CW/PW Doppler interrogation.
    """
    views = doppler_views()
    return jsonify({"count": len(views), "views": views})


# ─── /tee/stats ──────────────────────────────────────────────────────────────

@tee_graph_bp.get("/stats")
def get_stats():
    """
    GET /tee/stats
    """
    return jsonify(graph_stats())
