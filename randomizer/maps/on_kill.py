"""Private weapon/warhead spawning rules for reviewed on-kill rewards."""

from randomizer.rewards.on_kill import ON_KILL_BUFF_TYPES, ON_KILL_VARIANTS, on_kill_variant
from .base import _collision_safe_type_id, _remove_case_insensitive, _value_case_insensitive, parse_float
from .clone_references import _standalone_clone_values_from_maps
from .ini import all_section_value_maps_preserve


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
    """Allocate one spawn chain per variant in a player-clone batch."""

    def __init__(self, lines, installed, rules, reserved_ids, register):
        self.installed = {str(name).upper(): values for name, values in installed.items()}
        self.current = {str(name).upper(): values for name, values in all_section_value_maps_preserve(lines).items()}
        self.rules = rules
        self.reserved = reserved_ids
        self.register = register
        self.chains = {}

    def _values(self, section):
        section = section.upper()
        return _standalone_clone_values_from_maps(
            self.installed.get(section, {}), self.current.get(section, {}),
        )

    def _id(self, buff_id, kind, identity=''):
        return _collision_safe_type_id(
            f'RLRK{buff_id}{kind}{identity}',
            f'on-kill:{buff_id}:{kind}:{identity}', self.reserved,
        )

    def apply(
        self, unit_id, original_weapon, weapon_values, buff_types, identity,
        owner_faction=None,
    ):
        """Modify only a caller-owned weapon copy, returning the applied buff ID."""
        for buff_id in sorted(ON_KILL_BUFF_TYPES.intersection(buff_types)):
            variant = on_kill_variant(buff_id, unit_id)
            if not variant:
                continue
            expected = variant['attackers'][unit_id.upper()].get(original_weapon.upper())
            warhead_id = _reference(_value_case_insensitive(weapon_values, 'Warhead'))
            native_weapon = self.installed.get(original_weapon.upper(), {})
            native_projectile = _reference(_value_case_insensitive(native_weapon, 'Projectile'))
            projectile = _reference(_value_case_insensitive(weapon_values, 'Projectile'))
            if (not expected or warhead_id.upper() != expected
                    or not native_projectile or projectile.upper() != native_projectile.upper()
                    or any(_reference(_value_case_insensitive(weapon_values, flag)).lower() in ('true', 'yes', '1')
                           for flag in ('Spawner', 'Suicide', 'AreaFire', 'UseFireParticles', 'UseSparkParticles'))
                    or parse_float(_reference(_value_case_insensitive(weapon_values, 'RadLevel')), 0) > 0
                    or parse_float(_reference(_value_case_insensitive(weapon_values, 'Damage')), 0) <= 0):
                continue
            warhead = self._values(warhead_id)
            if (not _reference(_value_case_insensitive(warhead, 'Verses'))
                    or _reference(_value_case_insensitive(warhead, 'AffectsEnemies', 'yes')).lower() in ('no', 'false', '0')
                    or parse_float(_reference(_value_case_insensitive(warhead, 'CellSpread')), 0) > 0
                    or _reference(_value_case_insensitive(warhead, 'InfDeathAnim')).lower() not in ('', 'none', '<none>')
                    or _reference(_value_case_insensitive(warhead, 'InfDeath', '0')) in ('8', '9', '10')
                    or any(_reference(_value_case_insensitive(warhead, key)).lower() not in ('', 'none', '<none>')
                           for key in ('KillWeapon', 'KillWeapon.OnFirer'))):
                continue
            source_id = unit_id.upper()
            fallback_faction = variant['attacker_factions'].get(source_id)
            faction = (
                owner_faction
                if owner_faction in variant['spawn_units']
                else fallback_faction
            )
            spawn_unit = variant['spawn_units'].get(faction)
            if not spawn_unit:
                continue
            chain = self._chain(
                buff_id, {**variant, 'spawn_unit': spawn_unit},
            )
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

    def _spawn_unit(self, buff_id, variant):
        source = variant['spawn_unit'].upper()
        native = self.installed.get(source, {})
        registered = {_reference(value).upper() for value in self.installed.get('INFANTRYTYPES', {}).values()}
        if source not in registered or not native:
            return None
        if not variant['spawn_overrides']:
            return source
        spawn_id = self._id(buff_id, 'U')
        values = _standalone_clone_values_from_maps(native, variant['spawn_overrides'])
        _remove_case_insensitive(values, 'TechLevel', 'AllowedToStartInMultiplayer')
        if not _value_case_insensitive(values, 'Image'):
            values['Image'] = source
        values.update({'TechLevel': '-1', 'AllowedToStartInMultiplayer': 'no'})
        self.register('InfantryTypes', spawn_id)
        self.rules[spawn_id] = values
        return spawn_id

    def _chain(self, buff_id, variant):
        key = (buff_id, variant['spawn_unit'])
        if key in self.chains:
            return self.chains[key]
        # CreateUnit references need an already installed infantry type at art load.
        if variant['spawn_overrides']:
            return None
        spawn = self._spawn_unit(buff_id, variant)
        if not spawn or not self.installed.get('INVISIBLE'):
            return None
        suffix = variant['spawn_unit']
        animation = self._id(buff_id, 'A', suffix).upper()
        weapon = self._id(buff_id, 'SpawnW', suffix)
        warhead = self._id(buff_id, 'SpawnWH', suffix)
        for category, type_id in (('Animations', animation), ('WeaponTypes', weapon), ('Warheads', warhead)):
            self.register(category, type_id)
        self.rules[animation] = {'Image': variant['spawn_art'], 'CreateUnit': spawn}
        self.rules.setdefault(ANIMATION_REGISTRY, {})[animation] = variant['spawn_art']
        # A positive visual damage value selects AnimList. Zero verses and
        # explicit house gates stop every receiver from taking damage.
        self.rules[weapon] = {'Damage': '1', 'ROF': '1', 'Range': '1', 'Speed': '100',
                              'Projectile': 'Invisible', 'Warhead': warhead, 'Bright': 'no'}
        self.rules[warhead] = {
            'Verses': ','.join(['0%'] * 11), 'CellSpread': '0', 'AnimList': animation,
            'AffectsAllies': 'no', 'AffectsEnemies': 'no', 'AffectsOwner': 'no',
            'Wall': 'no', 'Wood': 'no', 'Tiberium': 'no', 'Malicious': 'no',
        }
        self.chains[key] = weapon
        return weapon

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
        if key in {'primary', 'secondary', 'eliteprimary', 'elitesecondary'}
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
