# Pykhang CAD/PDF for Revit 2025

Ribbon: **Pykhang Manage > Manage > Xuất CAD/PDF**. Reload pyRevit after installation.

This module adapts the recovered VieBIM CAD/PDF implementation supplied by the user.
Only export/UI source is included. Runtime dependencies are the local Revit 2025 API,
.NET 8 Windows Desktop, and the supplied ACadSharp 3.6.51 DLL. No VieBIM installation,
font resources, settings, updater, or command entry point is loaded.

`src/` contains editable C# source. Run `src/build.ps1` with .NET 8 SDK to rebuild.
The pyRevit launcher uses the shared `settings_manager` under `cad_pdf_export`.
No project settings or model changes are saved. Temporary link/crop changes are
rolled back after Revit writes DWG. PDF uses the native Revit exporter.

DWG modes: merged model, merged layout, one layout per drawing, and separate files.
Supported DWG versions: 2010, 2013, and 2018. The recovered 2007 choice was removed
because ACadSharp cannot write it; the original implementation silently wrote 2010.
Sheet/view selection, print sets, reorder, prefix/suffix, true colors, line properties,
crop/frame clipping, block flattening, image copying, xref binding, and optional
installed AutoCAD Core Console audit follow the recovered implementation.

Export reports identify missing image/xref/frame data and processing errors.
The `PYKHANG-anh` folder must accompany DWGs containing copied raster images.
Original source hashes, recovery evidence, and native test results live in
Historical CAD/PDF evidence is in the backup listed in
`docs/pykhang/PROJECT_CONTEXT.md`.

The core is loaded from bytes and cached by its SHA256, so rebuilding does not lock
the deployed DLL. All selection and Revit export calls stay on the Revit API thread.
CAD processing is local; AutoCAD Core Console is optional and was not exercised in
the native recovery acceptance tests. Large production models and actual RVT-link
coloring still require project-specific review of the exported drawings.
