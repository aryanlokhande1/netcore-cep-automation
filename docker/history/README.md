# Incremental image recipes

These build the candidate images on this host, each from the previous one:
`phase2b-candidate` → `viewer` → `segment` → `segment-agent`. They rely on images that exist only here, so they are
kept for rollback and for quick agent rebuilds. Build from the repository root with `-f docker/history/<file>`.

Reproducible builds use `docker/service.Dockerfile` (API service) and the root `Dockerfile` (both engines).
