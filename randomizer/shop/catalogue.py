"""Shop-facing adapters over canonical reward catalogue data."""

from functools import lru_cache

from randomizer.config.game_profile import CAMPAIGN_FILTER_BY_LABEL
from randomizer.config.schema import StaticConfigError
from randomizer.rewards.arsenal import arsenal_tier_for_tech_level
from randomizer.rewards.catalogue import (
    ALWAYS_AVAILABLE_TECH_IDS,
    BUFF_TARGETS,
    REWARD_POOL,
    buff_stack_limit,
    canonical_reward,
    linked_buff_variant_ids,
    shared_unit_buff_ids,
)
from randomizer.rewards.reloaded_roster import randomizer_unit_template_values
from randomizer.rewards.rules import tech_ids_for_rewards

from .config import SHOP_CONFIG
from .model import ShopCatalogueEntry, ShopRewardType


def canonical_reward_id(reward):
    source = {'name': reward} if isinstance(reward, str) else reward
    canonical = canonical_reward(source)
    return str(canonical.get('name') or '')


def canonical_reward_for_id(reward_id):
    return canonical_reward({'name': str(reward_id)})


@lru_cache(maxsize=1)
def _unit_tiers():
    tiers = {}
    for unit_id, values in randomizer_unit_template_values().items():
        raw_level = next(
            (
                value for key, value in values.items()
                if str(key).lower() == 'techlevel'
            ),
            1,
        )
        tiers[unit_id.upper()] = arsenal_tier_for_tech_level(raw_level)
    return tiers


def _root_access_unit(reward):
    tech_ids = sorted(tech_ids_for_rewards([reward]))
    return next((unit_id for unit_id in tech_ids if unit_id in BUFF_TARGETS), '')


def catalogue_entry(reward):
    canonical = canonical_reward(reward)
    reward_id = str(canonical.get('name') or '')
    kind = canonical.get('kind')
    if (
        not reward_id
        or reward_id in SHOP_CONFIG.excluded_reward_ids
        or kind in {'message', 'retired'}
        or canonical.get('enemy_reward')
    ):
        return None
    factions = tuple(str(item) for item in canonical.get('factions') or ())
    if kind == 'superweapon':
        target_id = str(canonical.get('superweapon') or '').upper()
        if not target_id:
            return None
        return ShopCatalogueEntry(
            reward_id,
            ShopRewardType.POWER_ACCESS,
            target_id,
            None,
            None,
            factions,
        )
    if kind == 'buff' and canonical.get('power_buff_type'):
        target_id = str(canonical.get('superweapon') or '').upper()
        if not target_id:
            return None
        return ShopCatalogueEntry(
            reward_id,
            ShopRewardType.POWER_BUFF,
            target_id,
            None,
            buff_stack_limit(canonical),
            factions,
        )
    if kind == 'buff':
        target_id = str(canonical.get('unit') or '').upper()
        if not target_id or (
            canonical.get('global_buff') and not canonical.get('shop_available')
        ):
            return None
        return ShopCatalogueEntry(
            reward_id,
            ShopRewardType.UNIT_BUFF,
            target_id,
            _unit_tiers().get(target_id, 'tier_1'),
            buff_stack_limit(canonical),
            factions,
        )
    target_id = _root_access_unit(canonical)
    if not target_id:
        return None
    return ShopCatalogueEntry(
        reward_id,
        ShopRewardType.UNIT_ACCESS,
        target_id,
        _unit_tiers().get(target_id, 'tier_1'),
        None,
        factions,
    )


def _validate_unit_target_prices(entries):
    access_targets = {
        entry.target_id for entry in entries
        if entry.reward_type is ShopRewardType.UNIT_ACCESS
    }
    buff_targets = {
        unit_id for entry in entries
        if entry.reward_type is ShopRewardType.UNIT_BUFF
        for unit_id in shared_unit_buff_ids(entry.target_id)
    }
    expected_targets = access_targets | buff_targets
    configured_targets = set(SHOP_CONFIG.unit_target_prices)
    missing = sorted(expected_targets - configured_targets)
    unknown = sorted(configured_targets - expected_targets)
    if missing or unknown:
        raise StaticConfigError(
            'Shop Mode unit_target_prices must exactly cover Shop unit '
            f'targets; missing={missing}, unknown={unknown} in shop_mode.json'
        )
    invalid_access = sorted(
        target_id for target_id, definition
        in SHOP_CONFIG.unit_target_prices.items()
        if (definition.run_access is not None) != (target_id in access_targets)
    )
    invalid_buffs = sorted(
        target_id for target_id, definition
        in SHOP_CONFIG.unit_target_prices.items()
        if (definition.run_buff is not None) != (target_id in buff_targets)
    )
    if invalid_access or invalid_buffs:
        raise StaticConfigError(
            'Shop Mode unit_target_prices availability does not match Shop '
            f'catalogue; access={invalid_access}, buffs={invalid_buffs} '
            'in shop_mode.json'
        )


def _validate_power_target_prices(entries):
    access_targets = {
        entry.target_id for entry in entries
        if entry.reward_type is ShopRewardType.POWER_ACCESS
    }
    buff_targets = {
        entry.target_id for entry in entries
        if entry.reward_type is ShopRewardType.POWER_BUFF
    }
    expected_targets = access_targets | buff_targets
    configured_targets = set(SHOP_CONFIG.power_target_prices)
    missing = sorted(expected_targets - configured_targets)
    unknown = sorted(configured_targets - expected_targets)
    if missing or unknown:
        raise StaticConfigError(
            'Shop Mode power_target_prices must exactly cover Shop power '
            f'targets; missing={missing}, unknown={unknown} in shop_mode.json'
        )
    invalid_access = sorted(
        target_id for target_id, definition
        in SHOP_CONFIG.power_target_prices.items()
        if (definition.run_access is not None) != (target_id in access_targets)
    )
    invalid_buffs = sorted(
        target_id for target_id, definition
        in SHOP_CONFIG.power_target_prices.items()
        if (definition.run_buff is not None) != (target_id in buff_targets)
    )
    invalid_permanent_access = sorted(
        target_id for target_id, definition
        in SHOP_CONFIG.power_target_prices.items()
        if (definition.permanent_access is not None)
        != (target_id in access_targets)
    )
    invalid_permanent_buffs = sorted(
        target_id for target_id, definition
        in SHOP_CONFIG.power_target_prices.items()
        if (definition.permanent_buff is not None)
        != (target_id in buff_targets)
    )
    if (
        invalid_access or invalid_buffs
        or invalid_permanent_access or invalid_permanent_buffs
    ):
        raise StaticConfigError(
            'Shop Mode power_target_prices availability does not match Shop '
            f'catalogue; access={invalid_access}, buffs={invalid_buffs}, '
            f'permanent_access={invalid_permanent_access}, '
            f'permanent_buffs={invalid_permanent_buffs} '
            'in shop_mode.json'
        )


@lru_cache(maxsize=1)
def shop_catalogue():
    entries = []
    seen = set()
    excluded = set(SHOP_CONFIG.excluded_reward_ids)
    for reward in REWARD_POOL:
        entry = catalogue_entry(reward)
        if (
            entry is None
            or entry.reward_id in seen
            or entry.reward_id in excluded
        ):
            continue
        seen.add(entry.reward_id)
        entries.append(entry)
    unknown_exclusions = sorted(excluded - seen - {
        canonical_reward_id(reward) for reward in REWARD_POOL
    })
    if unknown_exclusions:
        raise StaticConfigError(
            'Shop Mode excluded_reward_ids contains unknown rewards: '
            f'{unknown_exclusions} in shop_mode.json'
        )
    _validate_unit_target_prices(entries)
    _validate_power_target_prices(entries)
    return tuple(entries)


@lru_cache(maxsize=1)
def shop_catalogue_by_reward_id():
    return {entry.reward_id: entry for entry in shop_catalogue()}


@lru_cache(maxsize=1)
def shop_global_buff_target_ids():
    """Resolve immutable global targets once, as with the Shop catalogue."""
    return frozenset(
        entry.target_id for entry in shop_catalogue()
        if canonical_reward_for_id(entry.reward_id).get('global_buff')
    )


def shop_entry_excluded(entry, settings):
    """Apply the slot's Advanced exclusions to locally sourced Shop rewards."""
    if not settings or entry is None:
        return False
    target = entry.target_id
    if entry.reward_type is ShopRewardType.UNIT_ACCESS:
        excluded_units = settings.get('excluded_unit_access_ids', ())
        return bool(excluded_units and tech_ids_for_rewards(
            [canonical_reward_for_id(entry.reward_id)]
        ).intersection(excluded_units))
    if entry.reward_type is ShopRewardType.UNIT_BUFF:
        excluded_units = settings.get('excluded_unit_access_ids', ())
        if (excluded_units and target not in ALWAYS_AVAILABLE_TECH_IDS
                and linked_buff_variant_ids(target).intersection(excluded_units)):
            return True
        excluded_buffs = settings.get('excluded_unit_buff_types', {}).get(target, ())
        return bool(excluded_buffs and canonical_reward_for_id(
            entry.reward_id
        ).get('buff_type') in excluded_buffs)
    if target in settings.get('excluded_superweapon_ids', ()):
        return True
    excluded_buffs = settings.get('excluded_power_buff_types', {}).get(target, ())
    return bool(excluded_buffs and canonical_reward_for_id(
        entry.reward_id
    ).get('power_buff_type') in excluded_buffs)


def shop_entry_available(
    entry, *, campaign_filter, reward_mode, strict_faction=False
):
    """Filter access stock by faction; upgrades depend on owned access instead."""
    # Starters and other active access can fall outside the stock faction pool.
    # The catalogue UI and purchase validator check ownership for these buffs.
    if entry.reward_type in {ShopRewardType.UNIT_BUFF, ShopRewardType.POWER_BUFF}:
        return True
    filter_value = str(campaign_filter)
    selected_faction = CAMPAIGN_FILTER_BY_LABEL.get(
        filter_value, {}
    ).get('faction', filter_value)
    if strict_faction and filter_value != 'All Campaigns':
        allowed = {selected_faction, 'Neutral'}
        return bool(
            not entry.factions or allowed.intersection(entry.factions)
        )
    if reward_mode in {'Chaos', 'Randomizer Arsenal'}:
        return True
    allowed = (
        None if filter_value == 'All Campaigns'
        else {selected_faction, 'Neutral'}
    )
    return bool(
        allowed is None
        or not entry.factions
        or allowed.intersection(entry.factions)
    )


@lru_cache(maxsize=1)
def shop_always_available_unit_ids():
    """Return core mobile buff targets that need no purchased access."""
    entries = shop_catalogue()
    access_targets = {
        entry.target_id for entry in entries
        if entry.reward_type is ShopRewardType.UNIT_ACCESS
    }
    return frozenset(
        unit_id for unit_id, target in BUFF_TARGETS.items()
        if unit_id in ALWAYS_AVAILABLE_TECH_IDS
        and unit_id not in access_targets
        and target.get('category') in {
            'infantry', 'units', 'aircraft',
        }
    )
