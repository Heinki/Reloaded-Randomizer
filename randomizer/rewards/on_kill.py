"""Configuration for single-stack, player-only on-kill buffs."""

from randomizer.config.static import load_static_config
from randomizer.config.schema import StaticConfigError
from randomizer.config.game_profile import CONTENT_FACTIONS


def _load_variants():
    variants = {}
    attackers = set()
    for variant in load_static_config('rewards/on_kill.json')['variants']:
        if not isinstance(variant, dict):
            raise StaticConfigError('On-kill variants must be objects')
        required_strings = ('id', 'name', 'setting_label', 'description',
                            'victims', 'spawn_unit', 'spawn_art')
        if any(not isinstance(variant.get(key), str) or not variant[key].strip()
               for key in required_strings):
            raise StaticConfigError('On-kill variant has missing metadata')
        buff_id = variant['id']
        if (buff_id in variants or not isinstance(variant.get('enabled'), bool)
                or variant['victims'] not in {'infantry', 'buildings', 'all'}
                or type(variant.get('default_weight')) is not int
                or not 0 <= variant['default_weight'] <= 100):
            raise StaticConfigError(f'Invalid on-kill variant: {buff_id}')
        weapons = variant.get('attackers')
        if not isinstance(weapons, dict) or not weapons:
            raise StaticConfigError(f'No reviewed attackers for {buff_id}')
        normalized = {}
        for source, pairs in weapons.items():
            if (not isinstance(source, str) or not source or not isinstance(pairs, dict)
                    or not pairs or any(not isinstance(weapon, str) or not weapon
                        or not isinstance(warhead, str) or not warhead
                        for weapon, warhead in pairs.items())):
                raise StaticConfigError(f'Invalid weapon review for {buff_id}')
            source = source.upper()
            if source in attackers:
                raise StaticConfigError(f'Multiple on-kill variants for {source}')
            attackers.add(source)
            normalized[source] = {weapon.upper(): wh.upper() for weapon, wh in pairs.items()}
        overrides = variant.get('spawn_overrides', {})
        if not isinstance(overrides, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in overrides.items()
        ):
            raise StaticConfigError(f'Invalid spawn overrides for {buff_id}')
        spawn_units = variant.get('spawn_units', {})
        attacker_factions = variant.get('attacker_factions', {})
        if (
            not isinstance(spawn_units, dict)
            or not spawn_units
            or any(
                faction not in CONTENT_FACTIONS
                or not isinstance(unit_id, str)
                or not unit_id.strip()
                for faction, unit_id in spawn_units.items()
            )
            or not isinstance(attacker_factions, dict)
            or set(attacker_factions) != set(normalized)
            or any(
                source not in normalized
                or faction not in spawn_units
                for source, faction in attacker_factions.items()
            )
        ):
            raise StaticConfigError(f'Invalid faction spawn review for {buff_id}')
        variants[buff_id] = {
            **variant,
            'attackers': normalized,
            'attacker_factions': {
                source.upper(): faction
                for source, faction in attacker_factions.items()
            },
            'spawn_units': spawn_units,
            'spawn_overrides': overrides,
        }
    return variants


ON_KILL_VARIANTS = _load_variants()
ON_KILL_BUFF_TYPES = frozenset(ON_KILL_VARIANTS)


def on_kill_buff_definitions():
    return tuple({
        'id': variant['id'], 'name': variant['name'],
        'setting_label': variant['setting_label'],
        'description': variant['description'], 'requires_weapons': True,
        'requires_clone': True, 'default_weight': variant['default_weight'],
    } for variant in ON_KILL_VARIANTS.values() if variant['enabled'])


def on_kill_variant(buff_type, unit_id):
    variant = ON_KILL_VARIANTS.get(buff_type)
    if variant and variant['enabled'] and unit_id.upper() in variant['attackers']:
        return variant
    return None
