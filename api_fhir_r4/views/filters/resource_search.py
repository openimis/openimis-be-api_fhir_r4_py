from calendar import monthrange
from datetime import date, datetime, time, timedelta, timezone as utc
from functools import partial
import re
from uuid import UUID

from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.utils.translation import gettext as _
from rest_framework.exceptions import ValidationError

from .requestParameterFilter import (
    GenericRequestParameterFilter,
    QuerysetFilterABC,
    QuerysetStringParameter,
)


class PredicateFilter(QuerysetFilterABC):
    def apply_filter(self, queryset):
        return queryset.filter(self.value)


class SearchParameter:
    def __init__(self, kind, predicate):
        self.kind = kind
        self.predicate = predicate

    def __call__(self):
        return self

    def build_filter(self, value, modifier=None):
        if modifier:
            raise ValueError(
                _("Unsupported search modifier: %(modifier)s") % {"modifier": modifier}
            )
        return PredicateFilter(None, self.predicate(value))


def apply_resource_search(request, queryset, parameters):
    try:
        return GenericRequestParameterFilter(request, parameters).filter_queryset(queryset)
    except (ValueError, OverflowError) as error:
        raise ValidationError(str(error)) from error


def _match_string(fields, value, modifier=None):
    result = Q(pk__in=[])
    for field in fields:
        text_filter = QuerysetStringParameter(field).build_filter(value, modifier)
        result |= text_filter.apply_filter(_PredicateBuilder())
    return result


class _PredicateBuilder:
    @staticmethod
    def filter(**lookups):
        return Q(**lookups)


class StringSearchParameter(SearchParameter):
    def build_filter(self, value, modifier=None):
        return PredicateFilter(None, self.predicate(value, modifier))


def string(*fields):
    return StringSearchParameter("string", partial(_match_string, fields))


def split_search_values(raw):
    values = re.split(r"(?<!\\),", raw)
    return [value.replace(r"\,", ",") for value in values]


def tokens(predicate, *, system=None):
    def match(raw):
        result = Q(pk__in=[])
        for token in split_search_values(raw):
            namespace, separator, value = token.partition("|")
            if not separator:
                value = namespace
            elif namespace != ((system() if callable(system) else system) or ""):
                continue
            if not value:
                if separator and namespace:
                    result |= predicate(None)
                    continue
                raise ValueError(_("A token search requires a value."))
            result |= predicate(value)
        return result

    return SearchParameter("token", match)


def identifier(*fields, uuid_fields=("uuid",), numeric_fields=(), extra=None, field_systems=None):
    def match(value, candidate_fields=fields):
        result = Q(pk__in=[])
        for field in candidate_fields:
            result |= Q(**{field: value}) if value is not None else Q(**{f"{field}__isnull": False})
        for field in uuid_fields:
            result |= (
                _uuid_match(field, value) if value is not None else Q(**{f"{field}__isnull": False})
            )
        for field in numeric_fields:
            if (
                value is not None
                and re.fullmatch(r"[0-9]{1,18}", value)
                and str(int(value)) == value
            ):
                result |= Q(**{field: int(value)})
        if extra and value is not None:
            result |= extra(value)
        return result

    if not field_systems:
        return tokens(match)

    unscoped = tokens(match)

    def match_namespaces(raw):
        result = Q(pk__in=[])
        for token in split_search_values(raw):
            namespace, separator, value = token.partition("|")
            if not separator:
                result |= unscoped.predicate(token)
                continue
            if not namespace:
                if not value:
                    raise ValueError(_("A token search requires a value."))
                candidate_fields = [
                    field
                    for field in fields
                    if field not in field_systems or not field_systems[field]()
                ]
                result |= match(value, candidate_fields)
                continue
            for field, get_system in field_systems.items():
                if namespace == get_system():
                    lookup = field if value else f"{field}__isnull"
                    result |= Q(**{lookup: value if value else False})
        return result

    return SearchParameter("token", match_namespaces)


def _uuid_match(field, value):
    try:
        parsed = UUID(value)
    except ValueError:
        return Q(pk__in=[])
    if str(parsed) != value:
        return Q(pk__in=[])
    return Q(**{field: parsed})


def logical_id(field="uuid"):
    def match(raw):
        result = Q(pk__in=[])
        for value in split_search_values(raw):
            result |= _uuid_match(field, value)
        return result

    return SearchParameter("token", match)


def reference(resource_type, *, uuid_field=None, text_field=None, predicate=None):
    def target(resource_id):
        result = Q(pk__in=[])
        if uuid_field:
            result |= _uuid_match(uuid_field, resource_id)
        if text_field:
            result |= Q(**{text_field: resource_id})
        if predicate:
            result |= predicate(resource_id)
        return result

    return references({resource_type: target})


def references(targets):
    def match(raw):
        result = Q(pk__in=[])
        for value in split_search_values(raw):
            parts = value.split("/")
            if len(parts) > 2 or not re.fullmatch(r"[A-Za-z0-9.-]{1,64}", parts[-1]):
                raise ValueError(_("Expected a reference in the form id or ResourceType/id."))
            for resource_type, predicate in targets.items():
                if len(parts) == 1 or parts[0] == resource_type:
                    result |= predicate(parts[-1])
        return result

    return SearchParameter("reference", match)


def coded(field, mapping, *, system=None):
    def match(value):
        values = mapping() if callable(mapping) else mapping
        result = Q(pk__in=[])
        for db_value, code in values.items():
            if code == value or value is None:
                if db_value is None:
                    result |= Q(**{f"{field}__isnull": True})
                else:
                    result |= Q(**{field: db_value})
        return result

    return tokens(match, system=system)


def date_search(field, *, timestamp=False):
    return SearchParameter("date", partial(_match_date, field, timestamp))


def _match_date(field, timestamp, value):
    prefix = value[:2] if value[:2] in {"eq", "ne", "gt", "lt", "ge", "le", "sa", "eb"} else "eq"
    if prefix == value[:2]:
        value = value[2:]
    if re.fullmatch(r"[0-9]{4}", value):
        lower = date(int(value), 1, 1)
        upper = lower.replace(year=lower.year + 1)
    elif re.fullmatch(r"[0-9]{4}-[0-9]{2}", value):
        lower = date.fromisoformat(f"{value}-01")
        upper = lower + timedelta(days=monthrange(lower.year, lower.month)[1])
    elif parsed := parse_date(value):
        lower, upper = parsed, parsed + timedelta(days=1)
    elif timestamp and (parsed := parse_datetime(value)):
        lower = parsed
        if re.search(r":[0-9]{2}:[0-9]{2}", value):
            fraction = re.search(r"[.,]([0-9]+)", value)
            precision = 10 ** (6 - min(len(fraction[1]), 6)) if fraction else 1000000
            upper = lower + timedelta(microseconds=precision)
        else:
            upper = lower + timedelta(minutes=1)
    else:
        raise ValueError(_("Expected a FHIR search date."))
    if timestamp:
        lower, upper = (_as_datetime(bound) for bound in (lower, upper))
    minimum = Q(**{f"{field}__gte": lower})
    maximum = Q(**{f"{field}__lt": upper})
    within = minimum & maximum
    return {
        "eq": within,
        "ne": ~within & Q(**{f"{field}__isnull": False}),
        "gt": ~maximum & Q(**{f"{field}__isnull": False}),
        "sa": Q(**{f"{field}__gte": upper}),
        "lt": ~minimum & Q(**{f"{field}__isnull": False}),
        "eb": Q(**{f"{field}__lt": lower}),
        "ge": minimum,
        "le": maximum,
    }[prefix]


def _as_datetime(value):
    if not isinstance(value, datetime):
        value = datetime.combine(value, time.min)
    if settings.USE_TZ and timezone.is_naive(value):
        return timezone.make_aware(value)
    if not settings.USE_TZ and timezone.is_aware(value):
        return timezone.make_naive(value, utc.utc)
    return value


class ResourceSearchMixin:
    def get_search_parameters(self, queryset):
        return self.search_parameters

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        if getattr(self, "action", None) == "list":
            return apply_resource_search(
                self.request, queryset, self.get_search_parameters(queryset)
            )
        return queryset
