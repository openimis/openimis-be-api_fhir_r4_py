from rest_framework import viewsets

from api_fhir_r4.mixins import MultiIdentifierRetrieverMixin, MultiIdentifierUpdateMixin
from api_fhir_r4.model_retrievers import (
    UUIDIdentifierModelRetriever,
    CodeIdentifierModelRetriever,
)
from api_fhir_r4.permissions import FHIRApiLocationPermissions
from api_fhir_r4.serializers import LocationSerializer, LocationSiteSerializer
from api_fhir_r4.views.fhir.base import BaseFHIRView
from api_fhir_r4.views.filters.resource_search import (
    ResourceSearchMixin,
    identifier,
    logical_id,
    reference,
    string,
)
from api_fhir_r4.views.filters import ValidityFromRequestParameterFilter
from location.models import HealthFacility, Location


class LocationViewSet(
    ResourceSearchMixin,
    BaseFHIRView,
    MultiIdentifierRetrieverMixin,
    viewsets.ModelViewSet,
    MultiIdentifierUpdateMixin,
):
    search_parameters = {
        "_id": logical_id(),
        "identifier": identifier("code"),
        "name": string("name"),
        "partof": reference("Location", uuid_field="parent__uuid"),
    }

    retrievers = [UUIDIdentifierModelRetriever, CodeIdentifierModelRetriever]
    serializer_class = LocationSerializer
    permission_classes = (FHIRApiLocationPermissions,)

    def get_search_parameters(self, queryset):
        if queryset.model is HealthFacility:
            return {**self.search_parameters, "partof": reference("Location", uuid_field="location__uuid")}
        return self.search_parameters

    def list(self, request, *args, **kwargs):
        physical_type = request.GET.get("physicalType")
        queryset = self.filter_queryset(self.get_queryset(physical_type))
        queryset = queryset.filter(validity_to__isnull=True).order_by("validity_from")
        if physical_type and physical_type == "si":
            self.serializer_class = LocationSiteSerializer
            serializer = LocationSiteSerializer(
                self.paginate_queryset(queryset), many=True, user=request.user
            )
        else:
            serializer = LocationSerializer(
                self.paginate_queryset(queryset), many=True, user=request.user
            )
        return self.get_paginated_response(serializer.data)

    def retrieve(self, *args, **kwargs):
        physical_type = self.request.GET.get("physicalType")
        if physical_type and physical_type == "si":
            self.serializer_class = LocationSiteSerializer
            self.queryset = self.get_queryset("si")
        response = super().retrieve(self, *args, **kwargs)
        return response

    def get_queryset(self, physicalType="area"):
        if physicalType == "si":
            hf_queryset = HealthFacility.get_queryset(None, self.request.user)
            queryset = (
                hf_queryset.select_related("location")
                .select_related("sub_level")
                .select_related("legal_form")
            )
        else:
            queryset = Location.get_queryset(None, self.request.user)
        return ValidityFromRequestParameterFilter(self.request).filter_queryset(
            queryset
        )
