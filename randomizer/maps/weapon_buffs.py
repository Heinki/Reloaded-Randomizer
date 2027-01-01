"""Player weapon clones, native variants, and veterancy rules."""

import re

from randomizer.rewards.reloaded_definitions import PROTECTION_BUFF_TYPES
from randomizer.config.tuning import (
    stacked_weapon_rof,
    PSI_WAVE_WEAPON_IDS,
    REVIEWED_WEAPON_BUFF_ALLOWLISTS,
    psi_wave_radius,
)

from ._shared import (
    BUFF_TARGETS,
    LIMITED_HERO_UNIT_IDS,
    MAX_COUNTRY_VETERAN_VALUE_LENGTH,
    SHARED_WEAPON_USER_IDS,
    WEAPON_STAT_BUFF_TYPES,
    all_section_value_maps,
    build_unit_usage_index,
    canonical_house_name,
    comma_items,
    house_category_suffix,
    map_house_records,
    parse_action_groups,
    player_controlled_houses,
    player_house_from_map,
    resolve_configured_helper_houses,
    scripted_enemy_house_pairs,
    section_lines,
    section_value_map_preserve,
    stacking_amount,
    stacking_multiplier,
    techno_type_possible_houses,
    unique_in_order,
    unit_usage_houses,
    unsafe_country_houses,
)
from .houses import production_house_names
from .buff_values import (
    INTERCEPTOR_BUFF_TYPES,
    _active_direct_buff_counts,
    _register_map_type,
    apply_unit_buff_value,
    apply_weapon_buff_value,
)
from .clone_references import (
    _standalone_clone_values_from_maps,
    _target_with_effective_unit_stats,
)
from .base import (
    _collision_safe_type_id,
    _remove_case_insensitive,
    _value_case_insensitive,
    format_multiplier,
    merge_unique_csv_bounded,
    parse_float,
)


def _is_direct_weapon_reference_key(key: object) -> bool:
    """Return whether a TechnoType key directly names one of its weapons."""
    lowered = str(key).lower()
    return (
        lowered in {'primary', 'secondary', 'eliteprimary', 'elitesecondary'}
        or re.fullmatch(r'(?:elite)?weapon\d+', lowered) is not None
    )


def clone_psi_wave_warhead(
    lines, rules, weapon, weapon_values, new_weapon_id, count,
    installed_sections, map_sections, reserved_ids,
):
    """Clone a wave's warhead so its radius upgrade only affects this weapon."""
    if weapon.upper() not in PSI_WAVE_WEAPON_IDS or not count:
        return None
    if str(_value_case_insensitive(weapon_values, 'AreaFire', '')).lower() not in {
        'yes', 'true', '1',
    }:
        return None
    warhead = str(_value_case_insensitive(weapon_values, 'Warhead', '')).casefold()
    warhead_values = _standalone_clone_values_from_maps(
        next((values for name, values in installed_sections.items()
              if name.casefold() == warhead), {}),
        next((values for name, values in map_sections.items()
              if name.casefold() == warhead), {}),
    )
    base = parse_float(_value_case_insensitive(warhead_values, 'CellSpread'), 0)
    if base <= 0:
        return None
    warhead_id = _collision_safe_type_id(
        new_weapon_id + 'WH', f'player-wave-warhead:{new_weapon_id}', reserved_ids
    )
    _remove_case_insensitive(warhead_values, 'CellSpread')
    warhead_values['CellSpread'] = format_multiplier(psi_wave_radius(base, count))
    _register_map_type(rules, lines, installed_sections, 'Warheads', warhead_id)
    rules[warhead_id] = warhead_values
    return warhead_id, base


CRYOGENIC_BUFF_TYPES = frozenset({'cryogenic_ammunition', 'cryogenic_ammunition_ii'})
CRYOGENIC_EFFECT_FRAMES = 21
CRYOGENIC_FIRE_INTERVAL = 45


def cryogenic_weapon_rof(reload_count):
    """Apply Reload to the recovery time between cryogenic shots."""
    return CRYOGENIC_EFFECT_FRAMES + stacked_weapon_rof(
        CRYOGENIC_FIRE_INTERVAL - CRYOGENIC_EFFECT_FRAMES, reload_count
    )


def clone_reviewed_weapon_warhead(
    lines, rules, weapon_values, weapon_id, buff_type,
    installed_sections, map_sections, reserved_ids,
):
    """Apply a reviewed on-hit effect to one weapon's private warhead."""
    weapon_id = str(weapon_id or '').upper()
    allowed_weapons = REVIEWED_WEAPON_BUFF_ALLOWLISTS.get(buff_type, set())
    if weapon_id not in allowed_weapons:
        return None
    warhead = str(_value_case_insensitive(weapon_values, 'Warhead', '')).strip()
    if not warhead:
        return None
    if parse_float(_value_case_insensitive(weapon_values, 'Damage'), 0) <= 0:
        return None
    # A preceding Necromancy pass may already own a private copy carrying a
    # KillWeapon chain. Build the on-hit variant from that current map-owned
    # copy so both mechanics survive on the same firing weapon.
    current = next((values for name, values in rules.items()
                    if name.casefold() == warhead.casefold()), {})
    if current:
        warhead_values = dict(current)
    else:
        warhead_values = _standalone_clone_values_from_maps(
            next((values for name, values in installed_sections.items()
                  if name.casefold() == warhead.casefold()), {}),
            next((values for name, values in map_sections.items()
                  if name.casefold() == warhead.casefold()), {}),
        )
    if not warhead_values:
        return None
    warhead_id = _collision_safe_type_id(
        f'{weapon_id}_{buff_type}WH',
        f'player-{buff_type}-warhead:{weapon_id}', reserved_ids,
    )
    if buff_type in CRYOGENIC_BUFF_TYPES:
        # SlowdownWeaponEffect is already the native attach type on this
        # weapon's warhead. A private instance strengthens it to the installed
        # 0.8x or 0.6x speed for 21 frames. The private weapon has a
        # separate recovery window so reapplication cannot be continuous.
        warhead_values['AttachEffect.AttachTypes'] = 'SlowdownWeaponEffect'
        warhead_values['AttachEffect.SpeedMultiplier'] = (
            '0.6' if buff_type == 'cryogenic_ammunition_ii' else '0.8'
        )
        warhead_values['AttachEffect.Duration'] = str(CRYOGENIC_EFFECT_FRAMES)
        warhead_values['AttachEffect.Cumulative'] = 'no'
    else:
        # Match the installed TargeterWH behavior and keep the effect isolated
        # to this weapon and its generated player clone.
        warhead_values['AttachEffect.Animation'] = 'TARGET_EFFECT'
        # Ares uses one duration for the armor and speed multipliers on this
        # warhead. Keep the 21-frame slow when both rewards are present.
        has_cryo = (
            'slowdownweaponeffect' in {
                name.casefold() for name in comma_items(
                    _value_case_insensitive(warhead_values, 'AttachEffect.AttachTypes', '')
                )
            }
            and _value_case_insensitive(warhead_values, 'AttachEffect.Duration')
            == str(CRYOGENIC_EFFECT_FRAMES)
        )
        warhead_values['AttachEffect.Duration'] = str(CRYOGENIC_EFFECT_FRAMES) if has_cryo else '20'
        warhead_values['AttachEffect.Cumulative'] = 'no'
        warhead_values['AttachEffect.ArmorMultiplier'] = '0.5'
    _register_map_type(rules, lines, installed_sections, 'Warheads', warhead_id)
    rules[warhead_id] = warhead_values
    return warhead_id


def spawned_missile_range_guard_rules(target, range_count):
    """Extend one reviewed spawned missile by its launcher's range gain."""
    support = (target or {}).get('spawned_missile_range_support')
    if not support or int(range_count) <= 0:
        return {}
    guard_range = float(support['base_guard_range']) + stacking_amount(
        'range', range_count
    )
    return {
        str(support['missile_id']): {
            'GuardRange': format_multiplier(guard_range),
        },
    }


def _inactive_allied_houses(lines, records, sections_by_lower, usage, player_houses):
    """Exclude cinematic allies only from inferred production, never actual usage."""
    allies = {
        canonical_house_name(records, ally)
        for player in player_houses
        for ally in records[player]['allies']
    }
    candidates = set()
    for house in allies.difference(player_houses):
        if not house:
            continue
        values = sections_by_lower.get(house.lower(), {})
        if all(values.get(key) == '0' for key in ('techlevel', 'iq', 'credits', 'nodecount')):
            candidates.add(house)
    if not candidates:
        return set()
    producers = production_house_names(records, sections_by_lower, usage)
    enemies = scripted_enemy_house_pairs(lines, records=records)
    return {
        house for house in candidates - producers
        if not any(frozenset((house.lower(), player.lower())) in enemies
                   for player in player_houses)
    }


def unit_weapon_buff_rules(
    lines,
    rewards,
    installed_sections=None,
    native_map_sections=None,
    configured_helper_houses=(),
    require_unlocked_access=True,
    additional_unlocked_tech_ids=None,
    share_basic_equivalent_buffs=False,
    unit_specific_mode=False,
    clone_handled=None,
    native_starting_buff_ids=(),
    excluded_unit_ids=(),
    excluded_player_houses=(),
    starting_cloak_ids=(),
    starting_production_exclusions=None,
):
    """Apply direct buffs only when their global type is safe for friendly houses.

    TechnoType and WeaponType values are global in the engine. Player and
    explicitly configured helper houses participate; any buff whose affected
    unit type or shared weapon is also used by an enemy is skipped.  A safely
    exclusive authored starting type may receive the same native stat edits as
    its player-production clone; this does not rewrite the placed object's ID.
    """
    installed_sections = installed_sections or {}
    native_map_sections = native_map_sections or {}
    installed_by_lower = {
        str(section).lower(): section for section in installed_sections
    }
    native_by_lower = {
        str(section).lower(): section for section in native_map_sections
    }
    sections = all_section_value_maps(lines)
    sections_by_lower = {
        str(name).lower(): values for name, values in sections.items()
    }
    reserved_ids = set(installed_by_lower) | set(sections_by_lower)
    records = map_house_records(lines, sections=sections)
    player_house = player_house_from_map(lines, records=records)
    if not player_house:
        return ({}, [], [])

    excluded_house_names = {
        str(house or '').lower() for house in excluded_player_houses
    }
    player_houses = [
        house
        for house in (
            player_controlled_houses(lines, records=records) or [player_house]
        )
        if house.lower() not in excluded_house_names
    ]
    helper_houses, _ = resolve_configured_helper_houses(
        records,
        configured_helper_houses,
        player_houses,
    )
    allowed_names = []
    for house in unique_in_order(player_houses + helper_houses):
        record = records.get(house, {})
        if not record:
            record = records.get(house + ' House', {})
        allowed_names.append(house)
        allowed_names.append(house.replace(' House', ''))
        if not house.lower().endswith(' house'):
            allowed_names.append(house + ' House')
        if record.get('country'):
            allowed_names.append(record['country'])
    allowed_houses = {name.lower() for name in allowed_names if name}
    usage_index = build_unit_usage_index(lines)
    # GDI08A_TS's GDI2 inherits GDICountry for a single scripted Carryall.
    # It cannot produce the player's starting army.
    inactive_allies = _inactive_allied_houses(
        lines, records, sections_by_lower, usage_index, player_houses,
    ) if native_starting_buff_ids else set()
    starting_production_exclusions = starting_production_exclusions or {}
    possible_house_cache = {}

    def possible_native_houses(unit_id, effective_values=None):
        unit_upper = str(unit_id).upper()
        if unit_upper in possible_house_cache:
            return possible_house_cache[unit_upper]
        if effective_values is None:
            installed_name = installed_by_lower.get(unit_upper.lower())
            native_name = native_by_lower.get(unit_upper.lower())
            effective_values = _standalone_clone_values_from_maps(
                installed_sections.get(installed_name, {})
                if installed_name else {},
                native_map_sections.get(native_name, {})
                if native_name else {},
            )
        possible = set(techno_type_possible_houses(
            lines,
            effective_values,
            records=records,
            sections=sections,
            sections_by_lower=sections_by_lower,
        ))
        possible_house_cache[unit_upper] = possible
        return possible

    counts_by_unit = _active_direct_buff_counts(
        rewards,
        require_unlocked_access=require_unlocked_access,
        additional_unlocked_tech_ids=additional_unlocked_tech_ids,
        share_basic_equivalent_buffs=share_basic_equivalent_buffs,
        unit_specific_mode=unit_specific_mode,
    )
    for unit_id in {
        str(unit_id or '').upper() for unit_id in excluded_unit_ids
    }:
        counts_by_unit.pop(unit_id, None)
    clone_handled = {
        str(unit_id).upper(): values
        for unit_id, values in (clone_handled or {}).items()
    }
    native_starting_buff_ids = {
        str(unit_id or '').upper()
        for unit_id in native_starting_buff_ids
        if str(unit_id or '').strip()
    }

    rule_sections = {}
    applied_units = []
    skipped_units = []
    for unit_id, counts in counts_by_unit.items():
        handled = clone_handled.get(unit_id.upper(), {})
        buff_native_start = unit_id.upper() in native_starting_buff_ids
        handled_unit_types = (
            set() if buff_native_start
            else set(handled.get('unit_buff_types', ()))
        )
        handled_weapon_ids = (
            set() if buff_native_start
            else {
                str(weapon).upper()
                for weapon in handled.get('weapon_ids', ())
            }
        )
        range_applied = 'range' in set(
            handled.get('clone_weapon_buff_types', ())
        )
        target = BUFF_TARGETS.get(unit_id, {})
        installed_name = installed_by_lower.get(unit_id.lower())
        native_name = native_by_lower.get(unit_id.lower())
        effective_values = _standalone_clone_values_from_maps(
            installed_sections.get(installed_name, {})
            if installed_name else {},
            native_map_sections.get(native_name, {})
            if native_name else {},
        )
        possible_producers = possible_native_houses(unit_id, effective_values)
        if buff_native_start:
            possible_producers = possible_producers.difference(
                inactive_allies, starting_production_exclusions.get(unit_id, ()),
            )
        unsafe_unit_houses = sorted({
            house
            for house in (
                unit_usage_houses(lines, unit_id, usage_index)
                | possible_producers
            )
            if house.lower() not in allowed_houses
        })

        applied = False
        direct_types = (
            set(counts) - WEAPON_STAT_BUFF_TYPES - handled_unit_types
        )
        # Keep story heroes and infiltration interactions visible. Only
        # ordinary untagged starting troops opt into native cloaking.
        if 'cloak' in direct_types and (
            not buff_native_start or unit_id not in starting_cloak_ids
            or unit_id in LIMITED_HERO_UNIT_IDS
            or any(str(_value_case_insensitive(effective_values, key, '')).lower()
                   in {'yes', 'true', '1'} for key in ('Agent', 'Infiltrate', 'Engineer'))
        ):
            direct_types.discard('cloak')
        if unsafe_unit_houses and direct_types:
            skipped_units.append(
                f'{target.get("label", unit_id)} ({", ".join(unsafe_unit_houses)})'
            )
        elif direct_types:
            unit_values = rule_sections.setdefault(unit_id, {})
            effective_target = _target_with_effective_unit_stats(
                target,
                effective_values,
                sections_by_lower.get('general'),
                resolve_interceptor_section=(
                    lambda name: _standalone_clone_values_from_maps(
                        installed_sections.get(installed_by_lower.get(str(name).strip().lower()), {}),
                        native_map_sections.get(native_by_lower.get(str(name).strip().lower()), {}),
                    )
                ) if INTERCEPTOR_BUFF_TYPES.intersection(direct_types) else None,
            )
            if 'passenger_capacity' in direct_types:
                # Native mission transports can deliberately override their
                # installed cargo/capture capacity. Add earned slots to that
                # authored value instead of replacing it from the installed
                # reward snapshot (ASOMNIA's Chrono Prison uses 24).
                authored_passengers = _value_case_insensitive(
                    section_value_map_preserve(lines, unit_id),
                    'Passengers',
                )
                if authored_passengers is not None:
                    try:
                        effective_target = dict(effective_target)
                        effective_target['passengers'] = int(
                            float(str(authored_passengers).strip())
                        )
                    except (TypeError, ValueError):
                        pass  # The effective target already has the fallback capacity.
            for buff_type in (
                'point_defense', 'extended_interception',
                'tiberium_infusion', 'radiation_shielding',
                'cybernetic_shielding', 'psychic_firewall',
                'health', 'armor', 'sight', 'ammo', 'storage', 'income',
                'passenger_capacity',
                'open_topped', 'self_healing', 'self_healing_cap',
                'self_healing_rate', 'cloak', 'sensors', 'cost',
                'speed',
            ):
                if buff_type in direct_types and apply_unit_buff_value(
                    unit_values,
                    effective_target,
                    buff_type,
                    counts[buff_type],
                ):
                    applied = True
            if not unit_values:
                rule_sections.pop(unit_id, None)

        weapon_buff_types = WEAPON_STAT_BUFF_TYPES.intersection(counts)
        if weapon_buff_types:
            # Reuse the isolated player upgrades on matching native slots.
            # TSE1 and TSNE1 share TSMinigun, so editing that weapon globally
            # would also change the opponent's starting infantry.
            if buff_native_start and not unsafe_unit_houses:
                upgrades = handled.get('weapon_clone_ids', {})
                for key, value in effective_values.items():
                    source = str(value).strip().upper()
                    if source not in upgrades or not _is_direct_weapon_reference_key(key):
                        continue
                    rule_sections.setdefault(unit_id, {})[key] = upgrades[source]
                    handled_weapon_ids.add(source)
                    applied = True
            for weapon, base_stats in target.get('weapons', {}).items():
                if weapon.upper() in handled_weapon_ids:
                    continue
                weapon_users = SHARED_WEAPON_USER_IDS.get(weapon.upper(), {unit_id})
                unsafe_weapon_houses = sorted({
                    house
                    for weapon_user in weapon_users
                    for house in (
                        unit_usage_houses(lines, weapon_user, usage_index)
                        | possible_native_houses(weapon_user)
                    )
                    if house.lower() not in allowed_houses
                })
                if unsafe_weapon_houses:
                    skipped_units.append(
                        f'{target.get("label", unit_id)} / {weapon} '
                        f'({", ".join(unsafe_weapon_houses)})'
                    )
                    continue
                weapon_source = _standalone_clone_values_from_maps(
                    installed_sections.get(installed_by_lower.get(weapon.lower())),
                    sections_by_lower.get(weapon.lower()),
                )
                if 'enhanced_burst' in weapon_buff_types:
                    base_stats = {
                        **base_stats,
                        'burst': parse_float(
                            _value_case_insensitive(weapon_source, 'Burst', 1), 1
                        ),
                    }
                weapon_values = {}
                special_warhead_buff = False
                for buff_type in (
                    'damage', 'range', 'reload', 'enhanced_burst',
                    'cryogenic_ammunition', 'cryogenic_ammunition_ii', 'target_painter',
                ):
                    if buff_type in weapon_buff_types:
                        if buff_type in {
                            'cryogenic_ammunition', 'cryogenic_ammunition_ii',
                            'target_painter',
                        }:
                            source = _standalone_clone_values_from_maps(
                                weapon_source, weapon_values,
                            )
                            warhead_id = clone_reviewed_weapon_warhead(
                                lines, rule_sections, source, weapon,
                                buff_type, installed_sections, sections,
                                reserved_ids,
                            )
                            if warhead_id:
                                weapon_values['Warhead'] = warhead_id
                                if buff_type in CRYOGENIC_BUFF_TYPES:
                                    weapon_values['ROF'] = str(cryogenic_weapon_rof(
                                        counts.get('reload', 0)
                                    ))
                                buff_applied = True
                                special_warhead_buff = True
                            else:
                                buff_applied = False
                        elif buff_type == 'range' and weapon.upper() in PSI_WAVE_WEAPON_IDS:
                            source = _standalone_clone_values_from_maps(
                                installed_sections.get(installed_by_lower.get(weapon.lower())),
                                sections_by_lower.get(weapon.lower()),
                            )
                            wave = clone_psi_wave_warhead(
                                lines, rule_sections, weapon, source, weapon,
                                counts[buff_type], installed_sections, sections, reserved_ids,
                            )
                            if wave:
                                weapon_values['Warhead'] = wave[0]
                            buff_applied = wave is not None
                        else:
                            buff_applied = apply_weapon_buff_value(
                                weapon_values, base_stats, buff_type, counts[buff_type],
                            )
                        applied = buff_applied or applied
                        if buff_type == 'range' and buff_applied:
                            range_applied = True
                if not weapon_values:
                    continue
                if special_warhead_buff:
                    source_weapon_values = _standalone_clone_values_from_maps(
                        installed_sections.get(installed_by_lower.get(weapon.lower())),
                        sections_by_lower.get(weapon.lower()),
                    )
                    source_weapon_values.update(weapon_values)
                    weapon_clone = _collision_safe_type_id(
                        f'RZ{unit_id}{weapon}BUFF',
                        f'player-special-weapon:{unit_id}:{weapon}', reserved_ids,
                    )
                    _register_map_type(
                        rule_sections, lines, installed_sections,
                        'WeaponTypes', weapon_clone,
                    )
                    rule_sections[weapon_clone] = source_weapon_values
                    unit_values = rule_sections.setdefault(unit_id, {})
                    for key, value in effective_values.items():
                        if (
                            str(value).strip().upper() == weapon.upper()
                            and _is_direct_weapon_reference_key(key)
                        ):
                            unit_values[key] = weapon_clone
                    applied = True
                else:
                    rule_sections.setdefault(weapon, {}).update(weapon_values)
        missile_range_rules = spawned_missile_range_guard_rules(
            target,
            counts.get('range', 0) if range_applied else 0,
        )
        for missile_id, support_values in missile_range_rules.items():
            missile_values = rule_sections.setdefault(missile_id, {})
            missile_values['GuardRange'] = format_multiplier(max(
                parse_float(support_values.get('GuardRange'), 0),
                parse_float(missile_values.get('GuardRange'), 0),
            ))
            applied = True
        if 'damage' in weapon_buff_types and target.get('special_damage_fields'):
            if unsafe_unit_houses:
                skipped_units.append(
                    f'{target.get("label", unit_id)} / spawned missile damage '
                    f'({", ".join(unsafe_unit_houses)})'
                )
            else:
                multiplier = stacking_multiplier('damage', counts['damage'])
                general_values = rule_sections.setdefault('General', {})
                for field, base_damage in target['special_damage_fields'].items():
                    general_values[field] = str(
                        max(base_damage + 1, int(round(base_damage * multiplier)))
                    )
                applied = True
        if applied:
            applied_units.append(target.get('label', unit_id))

    return (
        rule_sections,
        unique_in_order(applied_units),
        unique_in_order(skipped_units),
    )

def native_variant_unit_buff_rules(
    rewards,
    installed_sections,
    native_map_sections,
    source_unit_id,
    native_unit_ids,
    require_unlocked_access=True,
    additional_unlocked_tech_ids=None,
    share_basic_equivalent_buffs=False,
    unit_specific_mode=False,
):
    """Apply one earned unit's buffs to native scripted mission variants.

    Some campaign heroes convert through several exact TechnoType IDs and use
    native-type existence events. Cloning those IDs breaks the conversion and
    loss chain. This keeps every authored identity, applies direct stats from
    each mission base, and buffs each variant's map-local primary weapon.
    """
    source_unit_id = str(source_unit_id or '').upper()
    target = BUFF_TARGETS.get(source_unit_id, {})
    if not target:
        return {}, []
    installed_sections = installed_sections or {}
    native_map_sections = native_map_sections or {}
    counts = _active_direct_buff_counts(
        rewards,
        require_unlocked_access=require_unlocked_access,
        additional_unlocked_tech_ids=additional_unlocked_tech_ids,
        share_basic_equivalent_buffs=share_basic_equivalent_buffs,
        unit_specific_mode=unit_specific_mode,
    ).get(source_unit_id, {})
    # These identities are mission-spawned/scripted by definition. Cloaking
    # them can make player-controlled heroes invisible and unselectable when
    # no other friendly unit reveals their cell. A separately buildable player
    # clone, when present, remains eligible for the earned cloak reward.
    counts = {
        buff_type: count
        for buff_type, count in counts.items()
        if buff_type != 'cloak'
    }
    if not counts:
        return {}, []

    installed_by_lower = {
        str(section).lower(): section for section in (installed_sections or {})
    }
    native_by_lower = {
        str(section).lower(): section for section in (native_map_sections or {})
    }
    rule_sections = {}
    applied_ids = []
    weapon_ids = []
    missing = object()

    for native_unit_id in unique_in_order(
        str(item or '').upper() for item in native_unit_ids if item
    ):
        installed_name = installed_by_lower.get(native_unit_id.lower())
        native_name = native_by_lower.get(native_unit_id.lower())
        base_values = _standalone_clone_values_from_maps(
            installed_sections.get(installed_name, {}) if installed_name else {},
            native_map_sections.get(native_name, {}) if native_name else {},
        )
        if not base_values:
            continue
        effective_target = _target_with_effective_unit_stats(
            target, base_values, section_value_map_preserve(lines, 'General')
        )
        identity_target = BUFF_TARGETS.get(native_unit_id, target)
        updated_values = dict(base_values)
        applied = False
        for buff_type in (
            'tiberium_infusion', 'radiation_shielding',
            'cybernetic_shielding', 'psychic_firewall',
            'health', 'armor', 'sight', 'ammo', 'storage', 'income',
            'passenger_capacity',
            'open_topped', 'self_healing', 'self_healing_cap',
            'self_healing_rate', 'cloak', 'sensors', 'production',
            'cost', 'speed',
        ):
            if buff_type in counts:
                applied = (
                    apply_unit_buff_value(
                        updated_values,
                        identity_target if buff_type in PROTECTION_BUFF_TYPES else effective_target,
                        buff_type,
                        counts[buff_type],
                    )
                    or applied
                )
        if applied:
            changed_values = {}
            for key, value in updated_values.items():
                original = _value_case_insensitive(base_values, key, missing)
                if original is missing or str(original) != str(value):
                    changed_values[key] = value
            if changed_values:
                rule_sections[native_unit_id] = changed_values
                applied_ids.append(native_unit_id)

        for key, weapon_id in base_values.items():
            if str(key).lower() not in {'primary', 'eliteprimary'}:
                continue
            weapon_id = str(weapon_id or '').strip()
            if weapon_id and weapon_id.lower() not in {'none', '<none>'}:
                weapon_ids.append(weapon_id)

    weapon_buff_types = WEAPON_STAT_BUFF_TYPES.intersection(counts)
    for weapon_id in unique_in_order(weapon_ids):
        installed_name = installed_by_lower.get(weapon_id.lower())
        native_name = native_by_lower.get(weapon_id.lower())
        base_values = _standalone_clone_values_from_maps(
            installed_sections.get(installed_name, {}) if installed_name else {},
            native_map_sections.get(native_name, {}) if native_name else {},
        )
        if not base_values:
            continue
        base_stats = {
            'damage': parse_float(
                _value_case_insensitive(base_values, 'Damage', 0), 0
            ),
            'range': parse_float(
                _value_case_insensitive(base_values, 'Range', 0), 0
            ),
            'rof': parse_float(
                _value_case_insensitive(base_values, 'ROF', 0), 0
            ),
            'burst': parse_float(
                _value_case_insensitive(base_values, 'Burst', 1), 1
            ),
        }
        weapon_values = {}
        for buff_type in ('damage', 'range', 'reload', 'enhanced_burst'):
            if buff_type in weapon_buff_types:
                apply_weapon_buff_value(
                    weapon_values,
                    base_stats,
                    buff_type,
                    counts[buff_type],
                )
        if weapon_values:
            rule_sections.setdefault(weapon_id, {}).update(weapon_values)

    return rule_sections, applied_ids

def native_variant_veterancy_rules(
    lines,
    source_unit_id,
    native_unit_ids,
    source_clone_id='',
    configured_helper_houses=(),
    excluded_player_houses=(),
):
    """Extend an earned native-unit veterancy entry to scripted variants.

    Country Veteran* lists are the engine mechanism that promotes freshly
    created units.  Mission variants such as AHAMARTIA's ATANY keep exact
    identities for loss and respawn triggers, so they cannot inherit a cloned
    TANY identity. Only extend a list that already contains the earned source
    or its isolated player clone; this preserves the normal country-safety
    decision made earlier. Clone rewriting runs before this pass and normally
    substitutes the source ID, so checking only the native source skips variants.
    """
    source_unit_id = str(source_unit_id or '').upper()
    target = BUFF_TARGETS.get(source_unit_id, {})
    category = target.get('category')
    if category not in {'infantry', 'units', 'aircraft', 'defenses'}:
        return {}, []
    suffix = (
        'Buildings'
        if category == 'defenses'
        else house_category_suffix(target)
    )
    field = f'Veteran{suffix}'
    variants = unique_in_order(
        str(unit_id or '').upper() for unit_id in native_unit_ids if unit_id
    )
    if not variants:
        return {}, []
    earned_ids = {
        unit_id
        for unit_id in (
            source_unit_id,
            str(source_clone_id or '').upper(),
        )
        if unit_id
    }

    records = map_house_records(lines)
    excluded_names = {
        str(house or '').lower() for house in excluded_player_houses
    }
    player_houses = [
        house
        for house in player_controlled_houses(lines, records=records)
        if house.lower() not in excluded_names
    ]
    helper_houses, _ = resolve_configured_helper_houses(
        records,
        configured_helper_houses,
        player_houses,
    )
    allowed_houses = unique_in_order(player_houses + helper_houses)
    countries = unique_in_order(
        str(records.get(house, {}).get('country') or house.replace(' House', ''))
        for house in player_houses
        if house
    )
    rules = {}
    applied = []
    for country in countries:
        # A CountryType Veteran* field affects every inheriting House. Never
        # add native mission identities when an active enemy or neutral House
        # shares that country, even if the player's isolated clone is present.
        if unsafe_country_houses(
            lines,
            country,
            allowed_houses,
            records=records,
        ):
            continue
        current = str(
            _value_case_insensitive(
                section_value_map_preserve(lines, country), field, ''
            )
            or ''
        )
        current_ids = {item.upper() for item in comma_items(current)}
        if earned_ids.isdisjoint(current_ids):
            continue
        updated = merge_unique_csv_bounded(
            current,
            variants,
            MAX_COUNTRY_VETERAN_VALUE_LENGTH,
        )
        if updated == current:
            continue
        rules.setdefault(country, {})[field] = updated
        applied.extend(
            unit_id for unit_id in variants if unit_id not in current_ids
        )
    return rules, unique_in_order(applied)

def scripted_reinforcement_veterancy_rules(
    lines,
    veteran_unit_ids,
    configured_helper_houses=(),
    excluded_player_houses=(),
):
    """Promote eligible player reinforcement teams without widening rewards.

    Explicit VeteranLevel=0 resets rank; 2 and 3 force Veteran and Elite.
    The native member-creation switch leaves rank unchanged at 1. Preserve
    Country Veteran* eligibility for mixed teams; promote the whole team only
    when every TaskForce member has earned veterancy.
    """
    veteran_unit_ids = {
        str(unit_id or '').upper()
        for unit_id in veteran_unit_ids
        if unit_id
    }
    if not veteran_unit_ids:
        return {}, []

    sections = all_section_value_maps(lines)
    sections_by_lower = {
        str(section).lower(): values for section, values in sections.items()
    }
    records = map_house_records(lines, sections=sections)
    excluded = {
        str(house or '').lower() for house in excluded_player_houses
    }
    player_houses = [
        house
        for house in player_controlled_houses(lines, records=records)
        if house.lower() not in excluded
    ]
    helper_houses, _ = resolve_configured_helper_houses(
        records,
        configured_helper_houses,
        player_houses,
    )
    allowed_owners = set()
    for house in unique_in_order(player_houses + helper_houses):
        record = records.get(house, {})
        country = str(record.get('country') or house.replace(' House', ''))
        allowed_owners.update({
            house.lower(),
            house.replace(' House', '').lower(),
            country.lower(),
        })

    known_teams = {
        str(team_id).lower()
        for team_id in sections_by_lower.get('teamtypes', {}).values()
        if team_id
    }
    reinforcement_teams = set()
    for line in section_lines(lines, 'Actions'):
        if '=' not in line:
            continue
        _, groups = parse_action_groups(line.split('=', 1)[1])
        for group in groups:
            if group[0] not in {'7', '80', '107'}:
                continue
            reinforcement_teams.update(
                str(parameter).lower()
                for parameter in group[1:]
                if str(parameter).lower() in known_teams
            )

    rules = {}
    promoted = []
    for team_id in sorted(reinforcement_teams):
        team_values = sections_by_lower.get(team_id, {})
        if str(team_values.get('house', '')).lower() not in allowed_owners:
            continue
        taskforce_id = str(team_values.get('taskforce', '')).lower()
        members = [
            tokens[1].upper()
            for key, value in sections_by_lower.get(taskforce_id, {}).items()
            if str(key).isdigit()
            for tokens in ([item.strip() for item in str(value).split(',')],)
            if len(tokens) >= 2 and tokens[1]
        ]
        if not members or any(
            member not in veteran_unit_ids for member in members
        ):
            continue
        try:
            current_level = int(team_values.get('veteranlevel', 1))
        except (TypeError, ValueError):
            current_level = 1
        if current_level >= 2:
            continue
        rules[team_id] = {'VeteranLevel': '2'}
        promoted.append(team_id)
    return rules, promoted
