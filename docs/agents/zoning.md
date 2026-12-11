# Zoning Agent

## Purpose

Resolves a property address to its San José zoning district and parcel attributes,
then evaluates whether an ADU is permitted in that zone. Produces structured findings
for non-residential zones, hillside overlays, and ambiguous zone codes.

**Graph position:** `field_validator → zoning → report_generation`

## Two-Step GIS Lookup

### Step 1 — Census Geocoder

Calls `https://geocoding.geo.census.gov/geocoder/locations/onelineaddress` with the
resolved address (prefer `state.address`, fall back to `extracted_fields.address`).

Returns: `{ lat, lon, matched_address, confidence }`.

No API key required. Free, operated by the US Census Bureau.

### Step 2 — San José ArcGIS REST

Two parallel spatial point-intersect queries against the City's public ArcGIS
FeatureServer endpoints:

| Query | Endpoint | Returns |
|-------|----------|---------|
| Zoning | `Zoning_Districts/FeatureServer/0/query` | `zone_code`, `zone_name`, `zone_description` |
| Parcel | `San_Jose_Parcels/FeatureServer/0/query` | `apn`, `lot_area_sqft`, `address` |

Both use `geometryType=esriGeometryPoint`, `inSR=4326`, `spatialRel=esriSpatialRelIntersects`.

## ADU Zoning Evaluation

`evaluate_adu_constraints(zone_code, adu_subtype)` maps zone prefixes to permit status:

| Zone prefix | Permitted | Action |
|-------------|-----------|--------|
| R1, R2, R3, RM, RD, A | `True` | Informational finding only |
| RH | `True` | + high-severity constraint: geotechnical report likely required |
| PD | `"conditional"` | Medium warning: verify specific PD conditions |
| C, I, IP, IG, IL | `False` | Critical finding: ADU not permitted |
| Anything else | `"unknown"` | Medium warning: confirm with Planning Division |

## Graceful Degradation

Each step is independently optional:

1. No address → early exit with one `medium/missing` finding
2. Geocode fails → early exit with one `medium/ambiguous` finding
3. GIS queries fail (geocode succeeded) → "GIS lookup unavailable" informational finding
4. One GIS query fails, other succeeds → partial data used; no failure finding for the successful query

The agent never raises exceptions. All external calls use `timeout=10`.

## State Outputs

| Field | Type | Description |
|-------|------|-------------|
| `zoning_district` | `str \| None` | Zone code, e.g. `"R1-8"` |
| `parcel_info` | `dict \| None` | Combined geocode coords, zone data, parcel data, `adu_permitted`, source timestamp |
| `findings` | `list[Finding]` | Appended to shared findings list |
| `agent_log` | `list[str]` | Prefixed `[zoning]` |
| `errors` | `list[str]` | Non-fatal errors from GIS queries |
