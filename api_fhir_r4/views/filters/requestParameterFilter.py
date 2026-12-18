from abc import ABC, abstractmethod
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db.models import QuerySet
from typing import Dict, Callable, Any

from core.datetimes.ad_datetime import datetime


class QuerysetFilterABC(ABC):
    def __init__(self, field, value):
        self.field = field
        self.value = value

    @abstractmethod
    def apply_filter(self, queryset: QuerySet) -> QuerySet:
        """
        apply_filter should apply contained filter to given queryset and return the result.
        @param queryset: queryset the filter should be applied to
        @return: filtered queryset
        """
        pass


class QuerysetEqualFilter(QuerysetFilterABC):
    def apply_filter(self, queryset):
        return queryset.filter(**{self.field: self.value})


class QuerysetNotEqualFilter(QuerysetFilterABC):
    def apply_filter(self, queryset):
        return queryset.exclude(**{self.field: self.value})


class QuerysetGreaterThanFilter(QuerysetFilterABC):
    def apply_filter(self, queryset):
        return queryset.filter(**{f"{self.field}__gt": self.value})


class QuerysetLesserThanFilter(QuerysetFilterABC):
    def apply_filter(self, queryset):
        return queryset.filter(**{f"{self.field}__lt": self.value})


class QuerysetGreaterThanEqualFilter(QuerysetFilterABC):
    def apply_filter(self, queryset):
        return queryset.filter(**{f"{self.field}__gte": self.value})


class QuerysetLesserThanEqualFilter(QuerysetFilterABC):
    def apply_filter(self, queryset):
        return queryset.filter(**{f"{self.field}__lte": self.value})


class QuerysetApproximateDateFilter(QuerysetFilterABC):
    def apply_filter(self, queryset):
        range_size = (datetime.now() - self.value).days * 0.1
        value_start = self.value - timedelta(days=range_size)
        value_end = self.value + timedelta(days=range_size)
        return queryset.filter(**{f"{self.field}__range": (value_start, value_end)})


class QuerysetStringContainsFilter(QuerysetFilterABC):
    def apply_filter(self, queryset):
        return queryset.filter(**{f"{self.field}__icontains": self.value})


class QuerysetStringExactFilter(QuerysetFilterABC):
    def apply_filter(self, queryset):
        return queryset.filter(**{f"{self.field}__exact": self.value})


class QuerysetStringStartsWithFilter(QuerysetFilterABC):
    def apply_filter(self, queryset):
        return queryset.filter(**{f"{self.field}__istartswith": self.value})


class QuerysetInFilter(QuerysetFilterABC):
    def apply_filter(self, queryset):
        return queryset.filter(**{f"{self.field}__in": self.value})


class QuerysetNotInFilter(QuerysetFilterABC):
    def apply_filter(self, queryset):
        return queryset.exclude(**{f"{self.field}__in": self.value})


_NUMERIC_COMPARISON_FILTERS: Dict[str, Callable[[str, Any], QuerysetFilterABC]] = {
    "eq": lambda field, value: QuerysetEqualFilter(field, value),
    "ne": lambda field, value: QuerysetNotEqualFilter(field, value),
    "gt": lambda field, value: QuerysetGreaterThanFilter(field, value),
    "lt": lambda field, value: QuerysetLesserThanFilter(field, value),
    "ge": lambda field, value: QuerysetGreaterThanEqualFilter(field, value),
    "le": lambda field, value: QuerysetLesserThanEqualFilter(field, value),
}

_DATE_COMPARISON_FILTERS: Dict[str, Callable[[str, Any], QuerysetFilterABC]] = {
    **_NUMERIC_COMPARISON_FILTERS,
    "sa": lambda field, value: QuerysetGreaterThanEqualFilter(field, value),
    "eb": lambda field, value: QuerysetLesserThanEqualFilter(field, value),
    "ap": lambda field, value: QuerysetApproximateDateFilter(field, value),
}


class QuerysetParameterABC(ABC):
    def __init__(self, output_parameter):
        self.output_parameter = output_parameter
        self.accepted_prefixes = self._get_prefix_filter_mapping().keys()

    @abstractmethod
    def _get_prefix_filter_mapping(
        self,
    ) -> Dict[str, Callable[[str, Any], QuerysetFilterABC]]:
        """
        _get_prefix_filter_mapping should return a dict that maps respective prefixes from FHIR specification to lambdas
        capable of creating specific filters taking affected field and parsed parameter value as arguments.
        @return: {prefix: lambda creating filter} map
        """

    def build_filter(self, request_parameter_value, modifier=None):
        prefix, value = self._get_prefix_and_value(request_parameter_value)
        return self._get_prefix_filter_mapping()[prefix if prefix else "eq"](
            self.output_parameter, value
        )

    def _get_prefix_and_value(self, parameter):
        modifier = next(
            (
                modifier
                for modifier in self.accepted_prefixes
                if parameter.startswith(modifier)
            ),
            "",
        )
        output_value = self._parse_value(parameter[len(modifier):])
        return modifier, output_value

    def _parse_value(self, value):
        """
        Allow for custom parameter value parsing logic. _parse_value in case of parsing error should raise Value error
        with message containing {request_parameter} placeholder to insert parameter name
        @param value: value to be parsed
        @return: parsed value
        """
        return value


class QuerysetLastUpdatedParameter(QuerysetParameterABC):
    def _get_prefix_filter_mapping(self):
        return dict(_DATE_COMPARISON_FILTERS)

    def _parse_value(self, value):
        try:
            return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S")
        except Exception:
            raise ValueError("{request_parameter} value is not a valid datetime")


class QuerysetDateParameter(QuerysetParameterABC):
    """FHIR date/datetime search parameter supporting comparison prefixes."""

    _FORMATS = ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d")

    def _get_prefix_filter_mapping(self):
        return dict(_DATE_COMPARISON_FILTERS)

    def _parse_value(self, value):
        for fmt in self._FORMATS:
            try:
                return datetime.strptime(value, fmt)
            except Exception:
                continue
        raise ValueError("{request_parameter} value is not a valid date or datetime")


class QuerysetNumberParameter(QuerysetParameterABC):
    """FHIR number search parameter supporting comparison prefixes."""

    def _get_prefix_filter_mapping(self):
        return dict(_NUMERIC_COMPARISON_FILTERS)

    def _parse_value(self, value):
        try:
            parsed = Decimal(value)
        except (InvalidOperation, TypeError):
            raise ValueError("{request_parameter} value is not a valid number")
        if not parsed.is_finite():
            raise ValueError("{request_parameter} value is not a valid number")
        return parsed


class QuerysetStringParameter(QuerysetParameterABC):
    """FHIR string search parameter supporting default prefix match and :exact/:contains modifiers."""

    _MODIFIER_FILTERS = {
        None: QuerysetStringStartsWithFilter,
        "exact": QuerysetStringExactFilter,
        "contains": QuerysetStringContainsFilter,
    }

    def _get_prefix_filter_mapping(self):
        return {}

    def build_filter(self, request_parameter_value, modifier=None):
        if modifier not in self._MODIFIER_FILTERS:
            raise ValueError(
                f"{{request_parameter}} does not support modifier ':{modifier}'"
            )
        filter_cls = self._MODIFIER_FILTERS[modifier]
        return filter_cls(self.output_parameter, self._parse_value(request_parameter_value))


class QuerysetTokenParameter(QuerysetParameterABC):
    """FHIR token search parameter supporting eq/ne and comma-separated OR lists."""

    def _get_prefix_filter_mapping(self):
        return {
            "eq": lambda field, value: (
                QuerysetInFilter(field, value)
                if isinstance(value, list)
                else QuerysetEqualFilter(field, value)
            ),
            "ne": lambda field, value: (
                QuerysetNotInFilter(field, value)
                if isinstance(value, list)
                else QuerysetNotEqualFilter(field, value)
            ),
        }

    def _parse_value(self, value):
        if "," in value:
            return [item.strip() for item in value.split(",") if item.strip()]
        return value


class QuerysetReferenceParameter(QuerysetTokenParameter):
    """FHIR reference search parameter accepting '<id>' or '<ResourceType>/<id>'."""

    @staticmethod
    def _extract_id(reference):
        return reference.strip().rsplit("/", 1)[-1]

    def _parse_value(self, value):
        parsed = super()._parse_value(value)
        if isinstance(parsed, list):
            return [self._extract_id(item) for item in parsed]
        return self._extract_id(parsed)


class RequestParameterFilterABC(ABC):
    def __init__(self, request):
        self.request = request

    @abstractmethod
    def _get_parameter_mapping(self) -> Dict[str, Callable[[], QuerysetParameterABC]]:
        """
        _get_parameter_mapping should return a dict mapping request parameters to lambdas capable of creating
        filters (allowing lazy loading)
        @return: {request parameter: lambda creating queryset parameter} map
        """

    def filter_queryset(self, queryset):
        parameter_mapping = self._get_parameter_mapping()
        output_queryset = queryset

        for raw_parameter in self.request.GET:
            param_name, _, modifier = raw_parameter.partition(":")
            if param_name not in parameter_mapping:
                continue
            output_parameter = parameter_mapping[param_name]()
            try:
                for raw_value in self.request.GET.getlist(raw_parameter):
                    if not raw_value:
                        continue
                    if modifier:
                        built_filter = output_parameter.build_filter(raw_value, modifier=modifier)
                    else:
                        built_filter = output_parameter.build_filter(raw_value)
                    output_queryset = built_filter.apply_filter(output_queryset)
            except ValueError as parsingError:
                raise ValueError(
                    str(parsingError).replace("{request_parameter}", raw_parameter)
                )

        return output_queryset


class GenericRequestParameterFilter(RequestParameterFilterABC):
    """Configurable request parameter filter accepting a declarative parameter mapping."""

    def __init__(self, request, parameter_mapping):
        super().__init__(request)
        self._parameter_mapping = parameter_mapping

    def _get_parameter_mapping(self):
        return self._parameter_mapping


class ValidityFromRequestParameterFilter(RequestParameterFilterABC):
    def _get_parameter_mapping(self):
        return {
            "_lastUpdated": lambda: QuerysetLastUpdatedParameter("validity_from"),
        }


class DateUpdatedRequestParameterFilter(RequestParameterFilterABC):
    def _get_parameter_mapping(self):
        return {
            "_lastUpdated": lambda: QuerysetLastUpdatedParameter("date_updated"),
        }
