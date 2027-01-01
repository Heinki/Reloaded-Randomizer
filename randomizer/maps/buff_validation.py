"""Validate that displayed unit buffs produced real generated INI changes."""

from randomizer.content.healing import self_healing_metadata
from randomizer.maps.buff_values import _active_direct_buff_counts
from randomizer.maps.clone_builder import _is_direct_weapon_reference_key
from randomizer.maps.ini import all_section_value_maps
from randomizer.maps.weapon_buffs import (
    CRYOGENIC_BUFF_TYPES, CRYOGENIC_EFFECT_FRAMES, CRYOGENIC_FIRE_INTERVAL,
)
from randomizer.rewards.catalogue import (
    BUFF_TARGETS,
    canonical_rewards,
    chrono_movement_stats,
    effective_buff_count,
    linked_buff_variant_ids,
    movement_speed_ceiling,
)
from randomizer.rewards.reloaded_definitions import PROTECTION_BUFF_TYPES
from randomizer.rewards.rules import buffs_with_unlocked_access, expand_equivalent_role_buffs
from .on_death import (
    SURVIVOR_BUFF_TYPES,
    survivor_death_effect_is_effective,
)
from .on_kill import on_kill_weapon_is_effective
from randomizer.rewards.on_kill import ON_KILL_BUFF_TYPES


_UNIT_BUFF_FIELDS = {
    'point_defense': (
        'Interceptor', 'Interceptor.Weapon',
        'Interceptor.GuardRange', 'Interceptor.EliteGuardRange',
    ),
    'extended_interception': (
        'Interceptor', 'Interceptor.Weapon',
        'Interceptor.GuardRange', 'Interceptor.EliteGuardRange',
    ),
    'tiberium_infusion': ('TiberiumHeal',),
    'radiation_shielding': ('ImmuneToRadiation',),
    'cybernetic_shielding': ('ImmuneToEMP',),
    'psychic_firewall': ('ImmuneToPsionics',),
    'emergency_ejection': ('DestroyAnim', 'DestroyAnim.Random'),
    'double_crew': ('DestroyAnim', 'DestroyAnim.Random'),
    'emergency_reserves': ('DestroyAnim', 'DestroyAnim.Random'),
    'health': ('Strength',),
    'armor': ('Strength',),
    'sight': ('Sight',),
    'ammo': ('Ammo',),
    'storage': ('Storage',),
    'income': ('ProduceCashAmount',),
    'passenger_capacity': ('Passengers',),
    'open_topped': ('OpenTopped',),
    'self_healing_cap': ('SelfHealing.Max',),
    'self_healing_rate': ('SelfHealing.Rate',),
    'cloak': ('Cloakable', 'Cloakable.Stages', 'CloakingSpeed', 'Cloakable.Allowed'),
    'sensors': ('Sensors', 'SensorsSight'),
    'production': ('BuildTimeMultiplier',),
    'cost': ('Cost',),
    'speed': ('Speed',),
    'build_limit': ('BuildLimit',),
    'building_limit': ('BuildLimit',),
}
_WEAPON_BUFF_FIELDS = {
    'necromancy': 'Warhead',
    'enhanced_burst': 'Burst',
    'damage': 'Damage',
    'range': 'Range',
    'reload': 'ROF',
    'cryogenic_ammunition': 'Warhead',
    'cryogenic_ammunition_ii': 'Warhead',
    'target_painter': 'Warhead',
}


def _lower_values(values):
    return {
        str(key).lower(): value
        for key, value in (values or {}).items()
    }


def _numeric(value):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _unit_fields_are_effective(
    buff_type,
    values,
    target,
    base_values=None,
    allow_existing=False,
    general_values=None,
):
    lowered = _lower_values(values)
    base_values = _lower_values(base_values)
    if buff_type == 'speed':
        chrono = chrono_movement_stats(base_values, general_values)
        if chrono:
            minimum = _numeric(lowered.get('chronominimumdelay'))
            distance_factor = _numeric(lowered.get('chronodistancefactor'))
            return (
                minimum is not None and 0 <= minimum < chrono['ChronoMinimumDelay']
            ) or (
                'ChronoDistanceFactor' in chrono and distance_factor is not None
                and distance_factor > chrono['ChronoDistanceFactor']
            )
    if buff_type == 'self_healing':
        enabled = str(lowered.get('selfhealing', '')).casefold() in {
            'yes', 'true', '1',
        }
        base_enabled = str(base_values.get('selfhealing', '')).casefold() in {
            'yes', 'true', '1',
        }
        if enabled and (allow_existing or not base_enabled):
            return True
        abilities = {
            ability.strip().casefold()
            for ability in str(lowered.get('veteranabilities', '')).split(',')
        }
        base_abilities = {
            ability.strip().casefold()
            for ability in str(base_values.get('veteranabilities', '')).split(',')
        }
        return 'self_heal' in abilities and (
            allow_existing or 'self_heal' not in base_abilities
        )
    if buff_type == 'self_healing_cap':
        if 'selfhealing.max' not in lowered:
            return False
        raw_maximum = str(lowered['selfhealing.max']).strip()
        actual = _numeric(raw_maximum.rstrip('%'))
        if actual is None:
            return False
        if raw_maximum.endswith('%'):
            actual /= 100
        base_caps = (
            self_healing_metadata(base_values, target.get('category'))['self_healing_caps']
            if base_values else target.get('self_healing_caps', (1, 1, 1))
        )
        return actual == 1 and (
            allow_existing or any(cap < 1 for cap in base_caps)
        )
    required = _UNIT_BUFF_FIELDS.get(buff_type, ())
    if not required or any(key.lower() not in lowered for key in required):
        return False
    if buff_type == 'cloak' and str(
        lowered['cloakable.allowed']
    ).strip().lower() not in {'yes', 'true', '1'}:
        return False
    if buff_type == 'sensors':
        radius = _numeric(lowered['sensorssight'])
        base = _numeric(base_values.get('sensorssight', target.get('sensor_sight', 0)))
        return (
            str(lowered['sensors']).strip().casefold() in {'yes', 'true', '1'}
            and radius is not None
            and radius > max(0, base or 0)
        )
    if buff_type in {'open_topped', 'cloak'}:
        base_enabled = (
            str(base_values.get(required[0].lower(), 'no')).strip().lower()
            == 'yes'
        )
        return (
            str(lowered[required[0].lower()]).strip().lower() == 'yes'
            and (allow_existing or not base_enabled)
        )
    if buff_type in {
        'tiberium_infusion', 'radiation_shielding',
        'cybernetic_shielding', 'psychic_firewall',
    }:
        return (
            str(lowered[required[0].lower()]).strip().casefold()
            in {'yes', 'true', '1'}
            and str(base_values.get(required[0].lower(), 'no'))
            .strip().casefold() not in {'yes', 'true', '1'}
        )
    if buff_type in {'point_defense', 'extended_interception'}:
        guard = _numeric(lowered['interceptor.guardrange'])
        base_guard = _numeric(base_values.get('interceptor.guardrange', 7))
        base_enabled = str(base_values.get('interceptor', 'no')).strip().casefold()
        range_increased = any(
            (current := _numeric(lowered.get(field))) is not None
            and current > (_numeric(base_values.get(field, base_guard)) or 0)
            for field in (
                'interceptor.guardrange', 'interceptor.veteranguardrange',
                'interceptor.eliteguardrange',
            )
        )
        return (
            str(lowered['interceptor']).strip().casefold() in {'true', 'yes', '1'}
            and guard is not None
            and (
                base_enabled not in {'true', 'yes', '1'}
                or range_increased
            )
        )
    actual = _numeric(lowered[required[0].lower()])
    if actual is None:
        return False
    base_field = {
        'health': 'strength',
        'armor': 'strength',
        'sight': 'sight',
        'ammo': 'ammo',
        'storage': 'storage',
        'income': 'produce_cash_amount',
        'passenger_capacity': 'passengers',
        'cost': 'cost',
        'speed': 'speed',
        'build_limit': 'build_limit',
        'building_limit': 'build_limit',
    }.get(buff_type)
    if buff_type == 'production':
        base = _numeric(base_values.get('buildtimemultiplier', 1))
        return base is not None and 0 < actual < base
    if buff_type == 'self_healing_rate':
        base = _numeric(base_values.get(
            'selfhealing.rate', target.get('self_healing_rate')
        ))
        return base is not None and 0 < actual < base
    base_key = required[0].lower()
    base = _numeric(base_values.get(base_key))
    if base is None:
        base = _numeric(target.get(base_field)) if base_field else None
    if base is None:
        return False
    if buff_type == 'cost':
        return actual < base
    if buff_type == 'speed':
        base_jumpjet_speed = _numeric(base_values.get('jumpjetspeed'))
        ceiling = movement_speed_ceiling(target)
        if (
            base_jumpjet_speed is not None and ceiling is not None
            and 0 < base_jumpjet_speed < ceiling
        ):
            jumpjet_speed = _numeric(lowered.get('jumpjetspeed'))
            return (
                jumpjet_speed is not None and jumpjet_speed > base_jumpjet_speed
                and actual >= base
            )
    return actual > base


def _weapon_field_is_effective(
    buff_type,
    unit_id,
    details,
    sections,
):
    field = _WEAPON_BUFF_FIELDS[buff_type]
    targets = details.get('weapon_base_stats') or BUFF_TARGETS.get(
        unit_id, {}
    ).get('weapons', {})
    target_names = {
        str(weapon_id).upper(): stats
        for weapon_id, stats in targets.items()
    }
    sections_by_id = {
        str(name).upper(): values for name, values in sections.items()
    }
    clone_values = sections_by_id.get(
        str(details.get('clone_id') or '').upper(), {}
    )
    live_weapons = {
        str(value).upper()
        for key, value in clone_values.items()
        if _is_direct_weapon_reference_key(key)
    }
    for source_weapon, clone_weapon in (
        details.get('weapon_clone_ids', {}) or {}
    ).items():
        # An unused private WeaponType does not upgrade the structure.
        # Verify the final clone still points to the changed weapon.
        if str(clone_weapon).upper() not in live_weapons:
            continue
        stats = target_names.get(str(source_weapon).upper(), {})
        weapon_values = _lower_values(sections_by_id.get(str(clone_weapon).upper(), {}))
        if buff_type == 'range' and 'psi_wave_radius' in stats:
            warhead = str(weapon_values.get('warhead') or '').upper()
            registered = {str(value).upper() for value in sections_by_id.get('WARHEADS', {}).values()}
            radius = _numeric(_lower_values(sections_by_id.get(warhead, {})).get('cellspread'))
            if warhead in registered and radius is not None and radius > stats['psi_wave_radius']:
                return True
            continue
        if buff_type in {
            'cryogenic_ammunition', 'cryogenic_ammunition_ii', 'target_painter',
        }:
            warhead_id = str(weapon_values.get('warhead') or '').upper()
            registered = {
                str(value).upper()
                for value in sections_by_id.get('WARHEADS', {}).values()
            }
            warhead_values = _lower_values(sections_by_id.get(warhead_id, {}))
            if warhead_id not in registered:
                continue
            if buff_type == 'target_painter':
                effective = (
                    _numeric(warhead_values.get('attacheffect.armormultiplier')) == 0.5
                    and _numeric(warhead_values.get('attacheffect.duration')) in {20, 21}
                )
            else:
                speeds = {0.6} if buff_type == 'cryogenic_ammunition_ii' else {0.6, 0.8}
                effective = (
                    _numeric(warhead_values.get('attacheffect.speedmultiplier'))
                    in speeds
                    and _numeric(warhead_values.get('attacheffect.duration'))
                    == CRYOGENIC_EFFECT_FRAMES
                    and _numeric(weapon_values.get('rof')) is not None
                    and _numeric(weapon_values.get('rof')) > CRYOGENIC_EFFECT_FRAMES
                )
            if effective:
                return True
            continue
        base_field = (
            'rof' if buff_type == 'reload'
            else 'burst' if buff_type == 'enhanced_burst'
            else buff_type
        )
        base = _numeric(stats.get(base_field))
        actual = _numeric(weapon_values.get(field.lower()))
        if base is None or actual is None:
            continue
        if buff_type == 'reload':
            if CRYOGENIC_BUFF_TYPES.intersection(details.get('clone_weapon_buff_types', ())):
                warhead_id = str(weapon_values.get('warhead') or '').upper()
                warhead = _lower_values(sections_by_id.get(warhead_id, {}))
                if _numeric(warhead.get('attacheffect.speedmultiplier')) in {0.6, 0.8}:
                    base = CRYOGENIC_FIRE_INTERVAL
            if actual < base:
                return True
        if buff_type != 'reload' and actual > base:
            return True
    return False


def _veteran_clone_is_registered(unit_id, clone_handled, sections):
    candidate_ids = linked_buff_variant_ids(unit_id) or {unit_id}
    clone_ids = {
        str(clone_handled.get(candidate, {}).get('clone_id') or '').upper()
        for candidate in candidate_ids
    } - {''}
    if not clone_ids:
        return False
    category = BUFF_TARGETS.get(unit_id, {}).get('category')
    field = {
        'infantry': 'veteraninfantry',
        'units': 'veteranunits',
        'aircraft': 'veteranaircraft',
        'defenses': 'veteranbuildings',
    }.get(category)
    if not field:
        return False
    for values in sections.values():
        raw = _lower_values(values).get(field)
        if raw is None:
            continue
        entries = {
            item.strip().upper()
            for item in str(raw).split(',')
            if item.strip()
        }
        if clone_ids.intersection(entries):
            return True
    return False


def validate_generated_unit_buff_changes(
    lines,
    rewards,
    clone_handled,
    *,
    require_unlocked_access=True,
    additional_unlocked_tech_ids=(),
    share_basic_equivalent_buffs=False,
    unit_specific_mode=False,
    global_production_unit_ids=(),
    excluded_unit_ids=(),
):
    """Compare active requested stacks with final clone/weapon INI sections."""
    sections = all_section_value_maps(lines)
    counts_by_unit = _active_direct_buff_counts(
        rewards,
        require_unlocked_access=require_unlocked_access,
        additional_unlocked_tech_ids=additional_unlocked_tech_ids,
        share_basic_equivalent_buffs=share_basic_equivalent_buffs,
        unit_specific_mode=unit_specific_mode,
        global_production_unit_ids=global_production_unit_ids,
    )
    excluded = {
        str(unit_id).upper() for unit_id in excluded_unit_ids
    }
    for unit_id in excluded:
        counts_by_unit.pop(unit_id, None)

    applied = []
    skipped = []
    for unit_id, counts in sorted(counts_by_unit.items()):
        target = BUFF_TARGETS.get(unit_id, {})
        peers = linked_buff_variant_ids(unit_id) or {unit_id}
        for buff_type, count in sorted(counts.items()):
            if buff_type in ON_KILL_BUFF_TYPES:
                candidates = (unit_id,) if target.get('linked_buff_source') else peers
                valid = any(
                    buff_type in details.get('clone_on_kill_buff_types', ())
                    and on_kill_weapon_is_effective(sections, details, buff_type)
                    for peer_id in candidates
                    if (details := clone_handled.get(peer_id))
                )
            elif buff_type in SURVIVOR_BUFF_TYPES:
                details = clone_handled.get(unit_id, {})
                valid = (
                    buff_type in set(details.get('clone_unit_buff_types', ()))
                    and survivor_death_effect_is_effective(sections, details)
                )
            elif buff_type in _WEAPON_BUFF_FIELDS:
                valid = False
                for peer_id in peers:
                    details = clone_handled.get(peer_id, {})
                    if buff_type not in set(
                        details.get('clone_weapon_buff_types', ())
                    ):
                        continue
                    if _weapon_field_is_effective(
                        buff_type,
                        peer_id,
                        details,
                        sections,
                    ):
                        valid = True
                        break
            else:
                candidates = (
                    peers
                    if buff_type in PROTECTION_BUFF_TYPES
                    and buff_type not in target.get('eligible_protection_buffs', ())
                    else (unit_id,)
                )
                valid = any(
                    buff_type in details.get('clone_unit_buff_types', ())
                    and _unit_fields_are_effective(
                        buff_type,
                        sections.get(str(details.get('clone_id') or ''), {}),
                        BUFF_TARGETS.get(peer_id, {}),
                        details.get('clone_base_values', {}),
                        allow_existing=bool(target.get('linked_buff_source')),
                        general_values=sections.get('General'),
                    )
                    for peer_id in candidates
                    if (details := clone_handled.get(peer_id))
                )
            entry = {
                'unit': unit_id,
                'buff_type': buff_type,
                'stacks': int(count),
            }
            if valid:
                applied.append(entry)
            else:
                entry['reason'] = (
                    'no changed private weapon field'
                    if buff_type in _WEAPON_BUFF_FIELDS
                    else 'no changed player-clone field'
                )
                skipped.append(entry)

    active = buffs_with_unlocked_access(
        rewards,
        require_unlocked_access=require_unlocked_access,
        additional_unlocked_tech_ids=additional_unlocked_tech_ids,
        share_basic_equivalent_buffs=share_basic_equivalent_buffs,
    )
    active = buffs_with_unlocked_access(
        expand_equivalent_role_buffs(active, enabled=share_basic_equivalent_buffs),
        require_unlocked_access=require_unlocked_access,
        additional_unlocked_tech_ids=additional_unlocked_tech_ids,
        share_basic_equivalent_buffs=share_basic_equivalent_buffs,
    )
    veteran_counts = {}
    for reward in canonical_rewards(active):
        if reward.get('kind') != 'buff' or reward.get('buff_type') != 'veteran':
            continue
        unit_id = str(reward.get('unit') or '').upper()
        veteran_counts[unit_id] = veteran_counts.get(unit_id, 0) + 1
        veteran_counts[unit_id] = effective_buff_count(
            reward,
            veteran_counts[unit_id],
        )
    for unit_id, count in sorted(veteran_counts.items()):
        entry = {'unit': unit_id, 'buff_type': 'veteran', 'stacks': count}
        if _veteran_clone_is_registered(unit_id, clone_handled, sections):
            applied.append(entry)
        else:
            entry['reason'] = 'player clone absent from VeteranTypes list'
            skipped.append(entry)

    return {
        'requested_effects': len(applied) + len(skipped),
        'requested_stacks': sum(
            entry['stacks'] for entry in applied + skipped
        ),
        'applied_effects': len(applied),
        'applied_stacks': sum(entry['stacks'] for entry in applied),
        'applied': applied,
        'skipped': skipped,
    }
