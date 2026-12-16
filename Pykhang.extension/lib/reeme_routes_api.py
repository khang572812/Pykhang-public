# -*- coding: utf-8 -*-
"""Register the «reeme» pyRevit Routes API used by «Gửi thẳng vào Revit» in REEME BIM VIEW.
Imported by Pykhang.extension/startup.py; needs pyRevit Routes enabled (port 48884 by default).

GET  /reeme/status  → open document
POST /reeme/apply   → check a change set, ask in Revit, apply (header X-REEME: 1 required)
"""
from pyrevit import HOST_APP, routes

import reeme_apply
import reeme_routes

api = routes.API("reeme")


def _refused(request):
    refused = reeme_routes.authorize(request.headers, request.data)
    if refused:
        return routes.make_response(data={"error": refused[1]}, status=refused[0])
    return None


@api.route("/status", methods=["GET"])
def reeme_status(doc, request):
    refused = _refused(request)
    if refused:
        return refused
    return reeme_routes.status(doc, HOST_APP.version)


@api.route("/apply", methods=["POST"])
def reeme_apply_changes(doc, request):
    refused = _refused(request)
    if refused:
        return refused
    try:
        payload = reeme_routes.read_body(request.data)
    except Exception as error:
        return routes.make_response(data={"error": "{0}".format(error)}, status=400)
    try:
        return reeme_routes.apply(
            doc, payload,
            run=lambda body, dry_run: reeme_apply.apply_in_revit(doc, body, dry_run=dry_run),
            confirm=reeme_routes.revit_confirm,
        )
    except Exception as error:
        return routes.make_response(data={"error": "Revit báo lỗi: {0}".format(error)}, status=500)
