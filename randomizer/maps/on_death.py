"""Private native animation chains for four faction-local survivor draws."""

from randomizer.maps.buff_values import _register_map_type
from randomizer.maps.base import _collision_safe_type_id, _value_case_insensitive


SURVIVOR_ANIMATION_REGISTRY = 'RLRSurvivorAnimations'
SURVIVOR_ANIMATION_IMAGE = 'PODRING'
SURVIVOR_BUFF_TYPES = frozenset({
    'emergency_ejection', 'double_crew', 'emergency_reserves',
})


class SurvivorDeathRules:
    """Build one four-stage owner-preserving chain per reviewed faction."""

    def __init__(
        self, lines, installed_sections, map_sections, rules, reserved_ids,
        survivor_rosters,
    ):
        self.lines = lines
        self.installed_sections = installed_sections
        self.map_sections = map_sections
        self.rules = rules
        self.reserved_ids = reserved_ids
        self.rosters = survivor_rosters
        self._chains = {}
        self._registered = set()

    def apply(self, clone_values, faction, buff_types):
        """Route all three equivalent reward IDs through the same four draws."""
        active = SURVIVOR_BUFF_TYPES.intersection(buff_types)
        if not active:
            return set()
        existing_destroy_anim = str(
            _value_case_insensitive(clone_values, 'DestroyAnim', '')
        ).strip()
        if existing_destroy_anim:
            return set()
        faction = str(faction or '').strip()
        pools = self.rosters.get(faction)
        if not pools or not all(pools.get(key) for key in (
            'tier_1', 'tier_2', 'tier_3', 'hero',
        )):
            return set()
        chain = self._chain(faction)
        if not chain:
            return set()
        clone_values['DestroyAnim'] = ','.join(chain)
        clone_values['DestroyAnim.Random'] = 'yes'
        return set(active)

    def _anim_id(self, faction, stage, allow_hero, index):
        short_faction = {
            'Allies': 'A', 'Soviets': 'S', 'Yuri': 'Y', 'GDI': 'G', 'Nod': 'N',
        }.get(faction, 'X')
        return _collision_safe_type_id(
            f'RDS{short_faction}{stage}{int(bool(allow_hero))}{index:02d}',
            f'survivor-animation:{faction}:{stage}:{allow_hero}:{index}',
            self.reserved_ids,
        )

    def _pool(self, faction, allow_hero):
        pools = self.rosters[faction]
        entries = list(pools['tier_1'] + pools['tier_2'] + pools['tier_3'])
        if allow_hero:
            entries.extend(pools['hero'])
        return tuple(sorted(set(entries)))

    def _ensure_stage(self, faction, stage, allow_hero):
        key = (faction, stage, bool(allow_hero))
        if key in self._chains:
            return self._chains[key]
        if stage >= 4:
            return ()
        pool = self._pool(faction, allow_hero)
        if not pool:
            return ()
        ids = tuple(
            self._anim_id(faction, stage, allow_hero, index)
            for index in range(len(pool))
        )
        self._chains[key] = ids
        hero_ids = set(self.rosters[faction]['hero'])
        for index, unit_id in enumerate(pool):
            animation_id = ids[index]
            if animation_id not in self._registered:
                _register_map_type(
                    self.rules, self.lines, self.installed_sections,
                    'Animations', animation_id,
                )
                self._registered.add(animation_id)
            values = {
                'Image': animation_id,
                'Start': '0',
                'End': '1',
                'Rate': '900',
                'LoopCount': '1',
                'CreateUnit': unit_id,
                'CreateUnit.Owner': 'Victim',
                'CreateUnit.RequireOwner': 'yes',
                'CreateUnit.ConsiderPathfinding': 'yes',
                'CreateUnit.AlwaysSpawnOnGround': 'yes',
            }
            if stage < 3:
                next_allow_hero = allow_hero and unit_id not in hero_ids
                next_ids = self._ensure_stage(
                    faction, stage + 1, next_allow_hero
                )
                if not next_ids:
                    continue
                values['CreateUnit.SpawnAnim'] = ','.join(next_ids)
            self.rules[animation_id] = values
            self.rules.setdefault(SURVIVOR_ANIMATION_REGISTRY, {})[
                animation_id
            ] = SURVIVOR_ANIMATION_IMAGE
        return ids

    def _chain(self, faction):
        if faction not in self._chains:
            first = self._ensure_stage(faction, 0, True)
        else:
            first = self._chains.get((faction, 0, True), ())
        return first


def survivor_animation_art_aliases(map_sections, art_sections):
    """Alias the installed native death animation into generated art IDs."""
    registry = {
        str(animation).upper(): str(source).upper()
        for animation, source in map_sections.get(
            SURVIVOR_ANIMATION_REGISTRY.upper(), {}
        ).items()
    }
    aliases = {}
    for animation, source in registry.items():
        source_art = art_sections.get(source)
        if not source_art:
            raise ValueError(
                f'Installed survivor animation art is missing: {source}'
            )
        map_animation = map_sections.get(animation, {})
        create_unit_keys = {
            'createunit': 'CreateUnit',
            'createunit.owner': 'CreateUnit.Owner',
            'createunit.requireowner': 'CreateUnit.RequireOwner',
            'createunit.considerpathfinding': 'CreateUnit.ConsiderPathfinding',
            'createunit.alwaysspawnonground': 'CreateUnit.AlwaysSpawnOnGround',
            'createunit.spawnanim': 'CreateUnit.SpawnAnim',
        }
        aliases[animation] = {
            'Translucent': str(source_art.get('translucent', 'yes')),
            'Flat': str(source_art.get('flat', 'yes')),
            'Image': source,
            'Start': '0',
            'End': '1',
            'Rate': '900',
            'LoopCount': '1',
            **{
                create_unit_keys[key.casefold()]: value
                for key, value in map_animation.items()
                if key.casefold() in create_unit_keys
            },
        }
    return aliases


def survivor_death_effect_is_effective(sections, details):
    """Require the generated clone to reference registered random animations."""
    normalized = {str(name).upper(): values for name, values in sections.items()}
    clone_id = str(details.get('clone_id') or '').upper()
    clone = normalized.get(clone_id, {})
    destroy_anim = str(_value_case_insensitive(clone, 'DestroyAnim', '')).strip()
    registered = {
        str(value).strip().upper()
        for value in normalized.get('ANIMATIONS', {}).values()
    }
    expected = {
        str(animation).upper()
        for animation in normalized.get(SURVIVOR_ANIMATION_REGISTRY.upper(), {})
    }
    values = [part.strip().upper() for part in destroy_anim.split(',') if part.strip()]
    return (
        bool(values)
        and str(_value_case_insensitive(clone, 'DestroyAnim.Random', '')).casefold()
        in {'yes', 'true', '1'}
        and all(value in registered and value in expected for value in values)
    )
