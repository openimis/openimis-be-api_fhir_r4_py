import logging
from collections import defaultdict
from datetime import datetime as py_datetime
from django.db.models import Q
from django.http import Http404
from itertools import chain
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework import status

from api_fhir_r4.defaultConfig import DEFAULT_CFG
from api_fhir_r4.mixins import (
    MultiIdentifierRetrieveManySerializersMixin,
    MultiIdentifierRetrieverMixin,
)
from api_fhir_r4.model_retrievers import (
    CodeIdentifierModelRetriever,
    DatabaseIdentifierModelRetriever,
    UUIDIdentifierModelRetriever,
)
from api_fhir_r4.multiserializer import modelViewset
from api_fhir_r4.permissions import (
    FHIRApiOrganizationPermissions,
    FHIRApiHealthServicePermissions,
    FHIRApiInsuranceOrganizationPermissions,
)
from api_fhir_r4.views.fhir.base import BaseMultiserializerFHIRView
from api_fhir_r4.views.filters.resource_search import (
    apply_resource_search, identifier, logical_id, split_search_values, string,
)
from rest_framework.exceptions import ValidationError
from django.utils.translation import gettext
from api_fhir_r4.serializers import (
    PolicyHolderOrganisationSerializer,
    HealthFacilityOrganisationSerializer,
    InsuranceOrganizationSerializer,
)
from api_fhir_r4.views.filters import (
    ValidityFromRequestParameterFilter,
    DateUpdatedRequestParameterFilter,
)
from location.models import HealthFacility
from core.models import ModuleConfiguration
from policyholder.models import PolicyHolder

logger = logging.getLogger(__name__)


class OrganisationViewSet(
    BaseMultiserializerFHIRView,
    modelViewset.MultiSerializerModelViewSet,
    MultiIdentifierRetrieveManySerializersMixin,
    MultiIdentifierRetrieverMixin,
):
    retrievers = [
        UUIDIdentifierModelRetriever,
        DatabaseIdentifierModelRetriever,
        CodeIdentifierModelRetriever,
    ]

    lookup_field = "identifier"
    search_parameters = {
        "_id": logical_id(),
        "identifier": identifier("code"),
        "name": string("name"),
    }

    @property
    def serializers(self):
        return {
            HealthFacilityOrganisationSerializer: (
                self._hf_queryset(),
                self._hf_serializer_validator,
                (FHIRApiHealthServicePermissions,),
            ),
            PolicyHolderOrganisationSerializer: (
                self._ph_queryset(),
                self._ph_serializer_validator,
                (FHIRApiOrganizationPermissions,),
            ),
            InsuranceOrganizationSerializer: (
                self._io_queryset(),
                self._io_serializer_validator,
                (FHIRApiInsuranceOrganizationPermissions,),
            ),
        }

    @classmethod
    def _hf_serializer_validator(cls, context):
        return cls._base_request_validator_dispatcher(
            request=context["request"],
            get_check=lambda x: cls._get_type_from_query(x) in ("prov", None),
            post_check=lambda x: cls._get_type_from_body(x) == "prov",
            put_check=lambda x: cls._get_type_from_body(x) in ("prov", None),
        )

    @classmethod
    def _ph_serializer_validator(cls, context):
        return cls._base_request_validator_dispatcher(
            request=context["request"],
            get_check=lambda x: cls._get_type_from_query(x) in ("bus", None),
            post_check=lambda x: cls._get_type_from_body(x) == "bus",
            put_check=lambda x: cls._get_type_from_body(x) in ("bus", None),
        )

    @classmethod
    def _io_serializer_validator(cls, context):
        return cls._base_request_validator_dispatcher(
            request=context["request"],
            get_check=lambda x: cls._get_type_from_query(x) in ("ins", None),
            post_check=lambda x: cls._get_type_from_body(x) == "ins",
            put_check=lambda x: cls._get_type_from_body(x) in ("ins", None),
        )

    @classmethod
    def _base_request_validator_dispatcher(
        cls, request: Request, get_check, post_check, put_check
    ):
        if request.method == "GET":
            return get_check(request)
        elif request.method == "POST":
            return post_check(request)
        elif request.method == "PUT":
            return put_check(request)
        return True

    def list(self, request, *args, **kwargs):
        resource_type = request.GET.get("resourceType")
        identifier = request.GET.get("code")
        if identifier:
            return self.retrieve(request, *args, **{**kwargs, "identifier": identifier})

        self._validate_list_model_request()
        filtered_querysets = {}  # {serialzer: qs}

        for serializer, (queryset, _, _) in self.get_eligible_serializers_iterator():
            queryset = self.filter_queryset(queryset)
            model = queryset.model
            if model is ModuleConfiguration:
                if resource_type in (None, "ins"):
                    filtered_querysets[dict, serializer] = [
                        insurer for insurer in self._insurance_search_records(queryset)
                        if self._matches_insurance_search(insurer)
                    ]
            else:
                filtered_querysets[model, serializer] = apply_resource_search(
                    request, queryset, self.get_search_parameters(queryset)
                )

        page = self.paginate_queryset(list(chain(*filtered_querysets.values())))
        data = self.__dispatch_page_data(page)
        serialized_data = self._serialize_dispatched_data(
            data, dict(filtered_querysets.keys()), user=request.user
        )
        data = self.get_paginated_response(serialized_data)
        return data

    def __dispatch_page_data(self, page):
        x = defaultdict(list)
        for r in page:
            x[type(r)].append(r)
        return x

    def retrieve(self, request, *args, **kwargs):
        self._validate_retrieve_model_request()
        retrieved = []
        errors = []
        for serializer, (qs, _, _) in self.get_eligible_serializers_iterator():
            if qs.model is not ModuleConfiguration:
                try:
                    ref_type, instance = self._get_object_with_first_valid_retriever(
                        qs, kwargs["identifier"]
                    )
                    if instance:
                        serializer = serializer(
                            instance, reference_type=ref_type, user=request.user
                        )
                        if serializer.data:
                            retrieved.append(serializer.data)
                except Exception as e:
                    # we will try with another retriever
                    errors.append(str(e))
            else:
                if qs.count() > 0:
                    data = self._get_insurance_organisation(
                        kwargs.get("identifier", None)
                    )
                else:
                    data = self._get_insurance_organisation_default(
                        kwargs.get("identifier", None)
                    )
                if data:
                    retrieved.append(data)

        if len(retrieved) > 1:
            raise ValueError(
                "Ambiguous retrieve result, object found for multiple serializers."
            )
        elif len(retrieved) == 0:
            if len(errors) > 0:
                raise Http404(
                    f"Resource for identifier {kwargs['identifier']} cannot be reloved:{','.join(errors)}"
                )
            else:
                raise Http404(
                    f"Resource for identifier {kwargs['identifier']} not found"
                )

        return Response(retrieved[0])

    @staticmethod
    def _insurance_search_records(queryset):
        module_config = queryset.first()
        if module_config is None:
            return [DEFAULT_CFG["R4_fhir_insurance_organisation_config"]]
        return module_config._cfg.get("insurer_organisation", [])

    def _matches_insurance_search(self, insurer):
        params = self.request.GET
        for key in params:
            name, _separator, modifier = key.partition(":")
            if name not in self.search_parameters:
                continue
            if modifier and (name != "name" or modifier not in ("exact", "contains")):
                raise ValidationError(
                    gettext("Unsupported search modifier: %(modifier)s") % {"modifier": modifier}
                )
            for value in filter(None, params.getlist(key)):
                if name == "_id":
                    matched = str(insurer["id"]) in split_search_values(value)
                elif name == "identifier":
                    matched = any(
                        str(insurer["code"]) in (token, token.removeprefix("|"))
                        for token in split_search_values(value)
                    )
                elif modifier == "exact":
                    matched = insurer["name"] == value
                elif modifier == "contains":
                    matched = value.casefold() in insurer["name"].casefold()
                else:
                    matched = insurer["name"].casefold().startswith(value.casefold())
                if not matched:
                    return False
        return True

    def _get_insurance_organisations(self):
        """method to get insurance organisation from module fhir config"""
        data = []
        serializer = InsuranceOrganizationSerializer()
        module_config = self._io_queryset()[0]._cfg
        if "insurer_organisation" in module_config:
            insurer_organisations = module_config["insurer_organisation"]
            for ins in insurer_organisations:
                data.append(serializer.to_representation(obj=ins))
        return data

    def _get_insurance_organisation(self, identifier):
        """method to get chosen insurance organisation from module fhir config"""
        insurer_organisations = self._get_insurance_organisations()
        if len(insurer_organisations) > 0:
            for ins in insurer_organisations:
                if identifier == f"{ins['id']}":
                    return ins

    def _get_insurance_organisation_default(self, identifier, user=None):
        """method to get chosen insurance organisation from default config if no config in db"""
        serializer = InsuranceOrganizationSerializer(user=user)
        default_insurance_organisation = DEFAULT_CFG[
            "R4_fhir_insurance_organisation_config"
        ]
        if identifier == f"{default_insurance_organisation['id']}":
            return serializer.to_representation(obj=default_insurance_organisation)

    def get_search_parameters(self, queryset):
        if queryset.model is PolicyHolder:
            return {**self.search_parameters, "_id": logical_id("id"), "name": string("trade_name")}
        return self.search_parameters

    def get_queryset(self):
        return HealthFacility.objects

    def _hf_queryset(self):
        queryset = HealthFacility.get_queryset(None, self.request.user).order_by(
            "validity_from"
        )
        return ValidityFromRequestParameterFilter(self.request).filter_queryset(
            queryset
        )

    def _ph_queryset(self):
        queryset = PolicyHolder.get_queryset(None, self.request.user).filter(
            is_deleted=False
        ).order_by("date_created")
        return DateUpdatedRequestParameterFilter(self.request).filter_queryset(queryset)

    def _io_queryset(self):
        now = py_datetime.now()  # can't use core config here...
        queryset = ModuleConfiguration.objects.filter(
            Q(is_disabled_until=None) | Q(is_disabled_until__lt=now),
            layer="be",
            module="api_fhir_r4",
        )
        return DateUpdatedRequestParameterFilter(self.request).filter_queryset(queryset)

    @classmethod
    def _get_type_from_body(cls, request):
        try:
            # See: http://hl7.org/fhir/R4/organization.html
            return request.data["type"][0]["coding"][0]["code"].lower()
        except KeyError:
            return None

    @classmethod
    def _get_type_from_query(cls, request):
        try:
            return request.GET["type"].lower()
        except KeyError:
            return None

    @staticmethod
    def _serialize_dispatched_data(data, serializer_models, user=None):
        serialized = []
        for model, model_data in data.items():
            serializer_cls = serializer_models[model]
            if model is dict:
                serializer = serializer_cls(user=user)
                serialized.extend(serializer.to_representation(obj=item) for item in model_data)
            else:
                serializer = serializer_cls(tuple(model_data), many=True, user=user)
                serialized.extend(serializer.data)
        return serialized

    def create(self, request, *args, **kwargs):
        """
        Override to ensure MultiSerializerCreateModelMixin.create() is used instead of
        BaseFHIRView's CreateModelMixin.create(). The base CreateModelMixin calls
        get_serializer() which returns MultiSerializerSerializerClass (a placeholder
        that doesn't accept data), causing the "no data=" error.
        """
        self._validate_create_request()
        results = []
        for serializer, _ in self.get_eligible_serializers_iterator():
            data = self._create_for_serializer(serializer, request, *args, **kwargs)
            results.append(data)

        headers = self.get_success_headers(results)
        response = results[0]  # By default there should be only one eligible serializer
        return Response(response, status=status.HTTP_201_CREATED, headers=headers)
