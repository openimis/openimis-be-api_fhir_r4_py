# FHIR R4 search

Search the enabled resource collections with `GET [base]/[Resource]?[parameters]`.
`GET [base]/metadata` lists the search parameters for the resources enabled in
the instance. Search results, including exact matches and empty results, are
returned in a FHIR `searchset` Bundle. Instance reads still use
`GET [base]/[Resource]/[id]`.

## Examples

- `Patient?identifier=987654321&name=Ndi&birthdate=1983-04`
- `Patient?family:exact=Ndiaye&given=Mi`
- `Coverage?patient=Patient/<id>&status=active`
- `Claim?provider=Organization/<id>&created=ge2025-01-01&created=lt2025-02-01`
- `ClaimResponse?request=Claim/<id>&outcome=complete`
- `Group?member=Patient/<id>`

Different filters and repeated occurrences of the same parameter are combined
with AND. Token and reference filters also accept comma-separated alternatives.
Reference values accept bare IDs or relative FHIR references. `_id` searches the
logical resource ID emitted by list responses.

Use `identifier=[value]` to search a business identifier regardless of its system,
or `identifier=|[value]` to match an identifier without a system. To give CHF
numbers a namespace, set `insuree_identifier_system` in
`R4_fhir_identifier_type_config` to the deployment's identifier URI. Patient
responses will emit that URI on the CHF identifier, and clients can search it
with `identifier=[system]|[value]`. Other existing identifier type codings are
independent of this namespace.

Coverage search follows the current policy representation. The beneficiary is
the family head, who can be found by CHF number or Patient UUID. ClaimResponse
`created` uses the recorded processing date when present and the claim version
date otherwise. Invoice status uses the corresponding FHIR lifecycle code.

Legacy selectors such as `physicalType` on Location and `resourceType` on
Practitioner or Invoice still select the openIMIS resource variant. Clients
using query-string identifiers as direct reads should move to instance reads
or process the search Bundle.

The existing `_lastUpdated` filters still use openIMIS record timestamps
(`validity_from` or `date_updated`). The new metadata lists the resource filters
introduced here. The eligibility request workflow and the named terminology
catalogs do not expose new collection searches.
