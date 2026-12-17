"""Installed-rules clone templates for approved C&C Reloaded content."""

from functools import lru_cache

from randomizer.config.game_profile import (
    ALLIED_SPY_RULES, CONTENT_FACTIONS, GENERATED_TYPE_PREFIX,
)
from randomizer.config.static import load_static_config
from randomizer.content.inventory import read_rules_sections, deferred_cabal_type_ids
from randomizer.content.transforms import linked_transform_families
from randomizer.content.variants import REDUNDANT_UNIT_VARIANTS


_CONTENT = load_static_config('rewards/reloaded_content_catalogue.json')[
    'content'
]
_LAB_TECH_LEVELS = {
    record['id'].upper(): str(record['unlock_tech_level'])
    for records in (*_CONTENT['units'].values(), _CONTENT['defenses'])
    for record in records
    if record.get('secret_lab')
}

# Reloaded writes an inline comment after the TS jumpjet projectile section
# header.  The catalogue's conservative INI reader consequently folds that
# projectile into TSJUMPJET.  Never copy those projectile-only fields into the
# standalone InfantryType: the bad Image=BULLET_01 clone crashes when built.
_CLONE_TEMPLATE_REMOVED_FIELDS = {
    'TSJUMPJET': frozenset({
        'AA', 'AG', 'Acceleration', 'Arm', 'Proximity', 'ROT', 'Ranged',
        'SubjectToCliffs', 'SubjectToElevation', 'SubjectToWalls',
    }),
}
_CLONE_TEMPLATE_OVERRIDES = {
    'SPY': ALLIED_SPY_RULES,
    'TSJUMPJET': {'Image': 'TSJUMPJET'},
}


def _approved_source_ids():
    result = set()
    sections, _source = read_rules_sections()
    deferred = deferred_cabal_type_ids(sections)
    for records in _CONTENT['units'].values():
        for record in records:
            if (str(record['id']).upper().endswith('_AI')
                    or record['id'].upper() in deferred
                    or record['id'].upper() in REDUNDANT_UNIT_VARIANTS):
                continue
            if any(
                faction in CONTENT_FACTIONS and review['status'] == 'approved'
                for faction, review in record['reviews'].items()
            ):
                result.add(record['id'].upper())
    for record in _CONTENT['defenses']:
        if str(record['id']).upper().endswith('_AI') or record['id'].upper() in deferred:
            continue
        if any(
            faction in CONTENT_FACTIONS and review['status'] == 'approved'
            for faction, review in record['reviews'].items()
        ):
            result.add(record['id'].upper())
    return frozenset(result)


APPROVED_CLONE_SOURCE_IDS = _approved_source_ids()


def randomizer_unit_id(source_id):
    clone_id = GENERATED_TYPE_PREFIX + str(source_id or '').strip().upper()
    if len(clone_id) > 24:
        raise ValueError(f'Generated TechnoType ID exceeds 24 bytes: {clone_id}')
    return clone_id


@lru_cache(maxsize=1)
def randomizer_unit_template_values():
    """Copy native installed values without changing authored map identities."""
    sections, _source = read_rules_sections()
    names = {str(name).upper(): name for name in sections}
    templates = {}
    missing = []
    source_ids = set(APPROVED_CLONE_SOURCE_IDS)
    for family in linked_transform_families(sections, source_ids).values():
        source_ids.update(family)
    for source_id in sorted(source_ids):
        actual = source_id if source_id in sections else names.get(source_id)
        values = dict(sections.get(actual, {})) if actual else {}
        if not values:
            missing.append(source_id)
            continue
        removed_fields = {
            field.casefold()
            for field in _CLONE_TEMPLATE_REMOVED_FIELDS.get(source_id, ())
        }
        values = {
            key: value
            for key, value in values.items()
            if str(key).casefold() not in removed_fields
        }
        values.update(_CLONE_TEMPLATE_OVERRIDES.get(source_id, {}))
        if source_id in _LAB_TECH_LEVELS:
            values['TechLevel'] = _LAB_TECH_LEVELS[source_id]
        values.setdefault('Image', source_id)
        templates[source_id] = values
    if missing:
        raise ValueError(
            'Installed rules lack approved clone source sections: '
            + ', '.join(missing)
        )
    return templates


@lru_cache(maxsize=None)
def randomizer_unit_ids_with_behavior(key, expected_value='yes'):
    wanted_key = str(key).strip().lower()
    wanted_value = str(expected_value).strip().lower()
    return frozenset(
        source_id
        for source_id, values in randomizer_unit_template_values().items()
        if any(
            str(name).strip().lower() == wanted_key
            and str(value).strip().lower() == wanted_value
            for name, value in values.items()
        )
    )


@lru_cache(maxsize=1)
def randomizer_unit_roster():
    templates = randomizer_unit_template_values()
    clone_ids = {
        source_id: randomizer_unit_id(source_id)
        for source_id in templates
    }
    return (), clone_ids, templates
