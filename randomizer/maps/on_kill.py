"""Private weapon/warhead spawning rules for on-kill rewards."""

from randomizer.rewards.on_kill import (
    ON_KILL_BUFF_TYPES, ON_KILL_VARIANTS, on_kill_spawn_unit,
)
from .base import _collision_safe_type_id, _remove_case_insensitive, _value_case_insensitive, parse_float
from .clone_references import _standalone_clone_values_from_maps
from .ini import all_section_value_maps_preserve
from .weapon_buffs import _is_direct_weapon_reference_key


ANIMATION_REGISTRY = 'RLROnKillAnimations'


def validate_on_kill_engine():
    """Refuse to launch a generated spawn chain with an incompatible Phobos."""
    from randomizer.core.paths import GAME_ROOT

    dll = GAME_ROOT / 'Phobos.dll'
    try:
        data = dll.read_bytes()
    except OSError as exc:
        raise ValueError(f'Cannot verify on-kill support in {dll}') from exc
    required = ('KillWeapon', 'KillWeapon.AffectsHouses', 'KillWeapon.Affects',
                'CreateUnit.Owner', 'CreateUnit.RequireOwner',
                'CreateUnit.AlwaysSpawnOnGround', 'CreateUnit.ConsiderPathfinding')
    if any(tag.encode('ascii') + b'\0' not in data for tag in required):
        raise ValueError('This Phobos.dll does not expose the reviewed on-kill tags')


def _reference(value):
    return str(value or '').partition(';')[0].strip()


class OnKillRules:
    """Allocate a private spawn chain for each buff and infantry type."""

    def __init__(self, lines, installed, rules, reserved_ids, register, *,
                 owner_family='', scope=''):
        self.installed = {str(name).upper(): values for name, values in installed.items()}
        self.current = {str(name).upper(): values for name, values in all_section_value_maps_preserve(lines).items()}
        self.rules = rules
        self.reserved = reserved_ids
        self.register = register
        self.owner_family = owner_family
        self.scope = scope
        self.chains = {}

    def _values(self, section):
        section = section.upper()
        return _standalone_clone_values_from_maps(
            self.installed.get(section, {}), self.current.get(section, {}),
        )

    def _id(self, buff_id, kind, identity):
        return _collision_safe_type_id(
            f'RLRK{buff_id}{kind}{identity}',
            f'on-kill:{buff_id}:{kind}:{identity}', self.reserved,
        )

    def apply(self, unit_id, weapon_values, buff_types, identity, *, attacker_factions=()):
        """Attach a spawn chain to a caller-owned damaging weapon copy."""
        active_buffs = ON_KILL_BUFF_TYPES.intersection(buff_types)
        if not active_buffs:
            return None
        warhead_id = _reference(_value_case_insensitive(weapon_values, 'Warhead'))
        projectile = _reference(_value_case_insensitive(weapon_values, 'Projectile'))
        if (not projectile or not warhead_id
                or _reference(_value_case_insensitive(weapon_values, 'Spawner')).lower() in ('true', 'yes', '1')
                or parse_float(_reference(_value_case_insensitive(weapon_values, 'Damage')), 0) <= 0):
            return None
        warhead = self._values(warhead_id)
        if (not _reference(_value_case_insensitive(warhead, 'Verses'))
                or _reference(_value_case_insensitive(warhead, 'AffectsEnemies', 'yes')).lower() in ('no', 'false', '0')):
            return None
        if _reference(_value_case_insensitive(warhead, 'KillWeapon')).lower() not in ('', 'none', '<none>'):
            return None
        for buff_id in sorted(active_buffs):
            variant = ON_KILL_VARIANTS[buff_id]
            if not variant['enabled']:
                continue
            source = (on_kill_spawn_unit(self.owner_family, attacker_factions, unit_id)
                      or variant['spawn_unit']).upper()
            if not self._values(source):
                continue
            chain = self._chain(buff_id, variant, source)
            if not chain:
                continue
            private_wh = self._id(buff_id, 'WH', identity)
            self.register('Warheads', private_wh)
            self._apply_warhead(warhead, chain, variant)
            self.rules[private_wh] = warhead
            _remove_case_insensitive(weapon_values, 'Warhead')
            weapon_values['Warhead'] = private_wh
            return buff_id
        return None

    def _spawn_clone(self, source, clones_by_source):
        clone = clones_by_source.get(source)
        if clone in self.rules:
            return clone
        clone = self._id('necromancy', 'U', f'{self.scope}|{source}')
        values = self._values(source)
        _remove_case_insensitive(values, 'TechLevel', 'AllowedToStartInMultiplayer')
        if not _value_case_insensitive(values, 'Image'):
            values['Image'] = source
        values.update({'TechLevel': '-1', 'AllowedToStartInMultiplayer': 'no'})
        self.register('InfantryTypes', clone)
        self.rules[clone] = values
        clones_by_source[source] = clone
        return clone

    def _chain(self, buff_id, variant, source):
        key = (buff_id, source)
        if key in self.chains:
            return self.chains[key][0]
        if not self.installed.get('INVISIBLE'):
            return None
        suffix = f'{self.scope}|{source}'
        animation = self._id(buff_id, 'A', suffix).upper()
        weapon = self._id(buff_id, 'SpawnW', suffix)
        warhead = self._id(buff_id, 'SpawnWH', suffix)
        for category, type_id in (('Animations', animation), ('WeaponTypes', weapon), ('Warheads', warhead)):
            self.register(category, type_id)
        self.rules[animation] = {'Image': variant['spawn_art']}
        self.rules.setdefault(ANIMATION_REGISTRY, {})[animation] = variant['spawn_art']
        # Positive damage selects AnimList. Zero verses and house gates prevent damage.
        self.rules[weapon] = {'Damage': '1', 'ROF': '1', 'Range': '1', 'Speed': '100',
                              'Projectile': 'Invisible', 'Warhead': warhead, 'Bright': 'no'}
        self.rules[warhead] = {
            'Verses': ','.join(['0%'] * 11), 'CellSpread': '0', 'AnimList': animation,
            'AffectsAllies': 'no', 'AffectsEnemies': 'no', 'AffectsOwner': 'no',
            'Wall': 'no', 'Wood': 'no', 'Tiberium': 'no', 'Malicious': 'no',
        }
        self.chains[key] = (weapon, animation)
        return weapon

    def finish(self, clones_by_source):
        """Resolve CreateUnit after the batch has applied all infantry buffs."""
        clones_by_source = dict(clones_by_source)
        for (_, source), (_, animation) in self.chains.items():
            self.rules[animation]['CreateUnit'] = self._spawn_clone(source, clones_by_source)

    @staticmethod
    def _apply_warhead(warhead, chain, variant):
        # Reloaded 2.7.0 carries the pre-rename Phobos parser keys.
        _remove_case_insensitive(warhead, 'KillWeapon', 'KillWeapon.AffectsHouses', 'KillWeapon.Affects')
        warhead.update({'KillWeapon': chain, 'KillWeapon.AffectsHouses': 'enemies',
                        'KillWeapon.Affects': variant['victims']})


def on_kill_art_aliases(map_sections, art_sections):
    """Create owner-required Phobos spawn animations from native art."""
    aliases = {}
    for animation, source in map_sections.get(ANIMATION_REGISTRY.upper(), {}).items():
        animation, source = animation.upper(), source.upper()
        spawn = map_sections.get(animation, {}).get('createunit')
        if not spawn or source not in art_sections:
            raise ValueError(f'Incomplete on-kill spawn art for {animation}')
        # The reviewed source is pure visual art. Only copy its visual fields.
        original = art_sections[source]
        aliases[animation] = {
            **{key: original[key.lower()] for key in ('Translucent', 'Flat', 'Layer', 'Rate', 'Start', 'End', 'Shadow') if key.lower() in original},
            'Image': source, 'CreateUnit': spawn,
            'Rate': '900', 'Start': '0', 'End': '1',
            'CreateUnit.Owner': 'Invoker', 'CreateUnit.RequireOwner': 'yes',
            'CreateUnit.AlwaysSpawnOnGround': 'yes', 'CreateUnit.ConsiderPathfinding': 'yes',
            'CreateUnit.Mission': 'Guard', 'CreateUnit.RandomFacing': 'no',
        }
    return aliases


def on_kill_weapon_is_effective(sections, details, buff_type):
    """Check private weapon, warhead, follow-up, and animation registrations."""
    normalized = {name.upper(): values for name, values in sections.items()}
    animations = {name.upper() for name in normalized.get(ANIMATION_REGISTRY.upper(), {})}
    registered = {value.upper() for value in normalized.get('ANIMATIONS', {}).values()}
    warheads = {value.upper() for value in normalized.get('WARHEADS', {}).values()}
    weapons = {value.upper() for value in normalized.get('WEAPONTYPES', {}).values()}
    clone = normalized.get(str(details.get('clone_id') or '').upper(), {})
    references = {
        _reference(value).upper() for key, value in clone.items()
        if _is_direct_weapon_reference_key(key)
    }
    for weapon in details.get('weapon_clone_ids', {}).values():
        if weapon.upper() not in references:
            continue
        wh = normalized.get(weapon.upper(), {}).get('warhead', '').upper()
        killing = normalized.get(wh, {})
        followup = killing.get('killweapon', '').upper()
        spawn_wh = normalized.get(followup, {}).get('warhead', '').upper()
        animation = normalized.get(spawn_wh, {}).get('animlist', '').upper()
        if (wh in warheads and followup in weapons and spawn_wh in warheads
                and animation in animations and animation in registered
                and killing.get('killweapon.affectshouses', '').lower() == 'enemies'
                and killing.get('killweapon.affects', '').lower() == ON_KILL_VARIANTS[buff_type]['victims']):
            return True
    return False
