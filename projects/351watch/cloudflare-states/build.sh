#!/bin/sh
# Workers Builds build step (root directory projects/351watch): put the October county census, which lives
# outside projects/351watch, next to the Dockerfile so the image can copy it.
set -eu
cp "../../research_notes/Meeting monitor national expansion/coverage_county_census.csv" cloudflare-states/census.csv
