from django.http import JsonResponse
from django.views.decorators.http import require_safe


def resource_capabilities(router):
    resources = []
    for resource_type, viewset, _basename in router.registry:
        parameters = getattr(viewset, "search_parameters", None)
        if not parameters:
            continue
        interactions = [{"code": "search-type"}]
        if hasattr(viewset, "retrieve"):
            interactions.append({"code": "read"})
        resources.append(
            {
                "type": resource_type,
                "interaction": interactions,
                "searchParam": [
                    {"name": name, "type": parameter.kind}
                    for name, parameter in sorted(parameters.items())
                ],
            }
        )
    return resources


@require_safe
def metadata(request, router):
    return JsonResponse(
        {
            "resourceType": "CapabilityStatement",
            "status": "active",
            "date": "2026-12-18",
            "kind": "instance",
            "implementation": {
                "description": "openIMIS FHIR API",
                "url": request.build_absolute_uri("./"),
            },
            "fhirVersion": "4.0.1",
            "format": ["json"],
            "rest": [{"mode": "server", "resource": resource_capabilities(router)}],
        },
        content_type="application/fhir+json",
    )
