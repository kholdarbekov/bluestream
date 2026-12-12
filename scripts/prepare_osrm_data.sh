#!/usr/bin/env bash
# Download the latest Uzbekistan map and prepare OSRM routing data for the
# self-hosted `osrm` compose service.
#
# RUN THIS ON A WORKSTATION, NEVER ON THE PI. osrm-extract/partition/customize
# need several GB of RAM; the serving container only mmaps the result.
# OSRM's data fingerprint checks OS, endianness and pointer size — NOT CPU
# architecture — so files prepared in a linux/amd64 or linux/arm64 container
# on a dev machine load fine on the Pi 5 (both are little-endian 64-bit
# Linux). The fingerprint DOES embed the OSRM version, so the data must be
# built with the exact image the `osrm` service runs. This script reads that
# image from docker-compose.yml; to upgrade OSRM, change the tag there first,
# then run this script.
#
# Steps:
#   1. Fetch Geofabrik's current uzbekistan-latest.osm.pbf (~125 MB) and
#      verify it against Geofabrik's .md5. Skipped when the PBF already in
#      ./osrm_data has that checksum (the map has not changed since then).
#   2. osrm-extract (car profile) -> osrm-partition -> osrm-customize (the MLD
#      pipeline `osrm-routed --algorithm mld` needs), in ./osrm_data.new/.
#   3. osrm-routed --trial=1 on the result: loads the dataset and exits, so a
#      broken or wrong-version build fails here, not on the Pi.
#   4. Only then: ./osrm_data -> ./osrm_data.prev (replacing any older one),
#      ./osrm_data.new -> ./osrm_data. A failure in steps 1-3 leaves
#      ./osrm_data untouched.
#
# Usage:  bash scripts/prepare_osrm_data.sh
#         OSRM_IMAGE=ghcr.io/project-osrm/osrm-backend:vX.Y.Z-debian bash scripts/prepare_osrm_data.sh
# Then ship it (docs/routing_engine_deploy_rollback.md §2):
#         rsync -av --delete ./osrm_data/ <prod-host>:<repo>/osrm_data/
set -euo pipefail

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
COMPOSE_FILE="${repo_root}/docker-compose.yml"
DATA_DIR="${repo_root}/osrm_data"
NEW_DIR="${repo_root}/osrm_data.new"
PREV_DIR="${repo_root}/osrm_data.prev"
DATASET="uzbekistan-latest"
PBF="${DATASET}.osm.pbf"
PBF_URL="https://download.geofabrik.de/asia/uzbekistan/${PBF}"

die() { echo "ERROR: $*" >&2; exit 1; }

for cmd in curl docker; do
    command -v "$cmd" >/dev/null || die "'$cmd' is not installed"
done

md5_of() {
    if command -v md5sum >/dev/null; then md5sum "$1" | awk '{print $1}'
    else md5 -q "$1"; fi
}

# The image of the `osrm` service in docker-compose.yml (the first `image:`
# line after `  osrm:`). NOTE: upstream publishes only `-debian` tags
# (multi-arch, covers the Pi); a bare `vX.Y.Z` tag fails with MANIFEST_UNKNOWN.
if [ -z "${OSRM_IMAGE:-}" ]; then
    OSRM_IMAGE="$(awk '/^  osrm:/{f=1} f && /^    image:/{print $2; exit}' "${COMPOSE_FILE}")"
    [ -n "${OSRM_IMAGE}" ] || die "could not read the osrm image from ${COMPOSE_FILE}"
fi
echo "OSRM image: ${OSRM_IMAGE}"
docker pull --quiet "${OSRM_IMAGE}" >/dev/null || die "cannot pull ${OSRM_IMAGE}"

rm -rf "${NEW_DIR}"
mkdir -p "${NEW_DIR}"
done_ok=0
trap '[ "${done_ok}" = 1 ] || echo "Failed — ${DATA_DIR} was not changed. Partial build left in ${NEW_DIR}." >&2' EXIT

# 1. Latest map, checksum-verified.
expected_md5="$(curl -fsSL "${PBF_URL}.md5" | awk '{print $1}')"
[[ "${expected_md5}" =~ ^[0-9a-f]{32}$ ]] || die "bad checksum from ${PBF_URL}.md5"

if [ -f "${DATA_DIR}/${PBF}" ] && [ "$(md5_of "${DATA_DIR}/${PBF}")" = "${expected_md5}" ]; then
    echo "Map unchanged since the last download — reusing ${DATA_DIR}/${PBF}"
    cp "${DATA_DIR}/${PBF}" "${NEW_DIR}/${PBF}"
else
    echo "Downloading ${PBF_URL} ..."
    curl -fL --retry 3 -o "${NEW_DIR}/${PBF}" "${PBF_URL}"
    [ "$(md5_of "${NEW_DIR}/${PBF}")" = "${expected_md5}" ] \
        || die "downloaded file does not match Geofabrik's checksum"
fi
echo "Map last modified: $(curl -fsSIL "${PBF_URL}" | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}' | tr -d '\r')"

# 2. Build.
run_osrm() { docker run --rm -v "${NEW_DIR}:/data" "${OSRM_IMAGE}" "$@"; }
echo "osrm-extract (car profile) ..."
run_osrm osrm-extract -p /opt/car.lua "/data/${PBF}"
echo "osrm-partition ..."
run_osrm osrm-partition "/data/${DATASET}.osrm"
echo "osrm-customize ..."
run_osrm osrm-customize "/data/${DATASET}.osrm"

# 3. Trial load. Write --trial=1, not --trial: as the last flag a bare
#    --trial swallows the dataset path.
echo "Trial load ..."
docker run --rm -v "${NEW_DIR}:/data:ro" "${OSRM_IMAGE}" \
    osrm-routed "/data/${DATASET}.osrm" --algorithm mld --mmap --trial=1

# 4. Swap.
rm -rf "${PREV_DIR}"
[ -d "${DATA_DIR}" ] && mv "${DATA_DIR}" "${PREV_DIR}"
mv "${NEW_DIR}" "${DATA_DIR}"
done_ok=1

echo
echo "Done. ${DATA_DIR} now holds the new map, built with ${OSRM_IMAGE}."
[ -d "${PREV_DIR}" ] && echo "The previous data is in ${PREV_DIR} (for rollback)."
du -sh "${DATA_DIR}"
echo
echo "Next: rsync -av --delete ./osrm_data/ <prod-host>:<repo>/osrm_data/"
echo "      then on the Pi: docker compose up -d --force-recreate osrm"
