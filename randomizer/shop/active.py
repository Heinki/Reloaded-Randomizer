"""Resolve active standalone Shop loadout from persisted state."""

import random

from randomizer.config.game_profile import CAMPAIGN_FILTER_BY_LABEL
from randomizer.missions.tier_one import (
    STANDARD_TIER_ONE_FAMILIES,
    TIER_ONE_GROUND_ROLES,
    TIER_ONE_NAVAL_ROLES,
    TIER_ONE_ROLE_MARKERS,
    TIER_ONE_ROLE_UNITS,
    normalize_tier_one_unit_ids,
    select_tier_one_defense_variants,
    select_tier_one_unit_variants,
)
from randomizer.rewards.rules import tech_ids_for_rewards

from .catalogue import (
    canonical_reward_for_id,
    catalogue_entry,
    shop_always_available_unit_ids,
)
from .archipelago import ap_automatic_reward_ids
from .model import ShopRewardType


_FACTION_FAMILIES = {
    'Allies': 'allies',
    'Soviets': 'soviets',
    'Yuri': 'yuri',
    'GDI': 'gdi',
    'Nod': 'nod',
}


def _starter_families(campaign):
    spec = CAMPAIGN_FILTER_BY_LABEL.get(str(campaign or 'All Campaigns'))
    family = _FACTION_FAMILIES.get(str((spec or {}).get('faction') or ''))
    return (family,) if family else tuple(STANDARD_TIER_ONE_FAMILIES)


def shop_starter_unit_ids(
    *, seed, starting_unit_ids, faction_filter, excluded_unit_ids=()
):
    """Resolve fixed Shop identities, or preserve saved concrete IDs."""
    if not starting_unit_ids:
        return ()
    families = _starter_families(faction_filter)
    requested_ids = normalize_tier_one_unit_ids(starting_unit_ids)
    if not set(requested_ids).intersection(TIER_ONE_ROLE_MARKERS.values()):
        return requested_ids
    ground_units = select_tier_one_unit_variants(
        random.Random(f'{seed}:shop-tier-one-units'),
        requested_ids,
        families=families,
        allowed_roles=TIER_ONE_GROUND_ROLES,
        excluded_unit_ids=excluded_unit_ids,
    )
    aircraft_families = tuple(
        family for family in families
        if family in TIER_ONE_ROLE_UNITS.get('basic_aircraft', {})
    )
    aircraft_units = select_tier_one_unit_variants(
        random.Random(f'{seed}:shop-tier-one-aircraft'),
        requested_ids,
        families=aircraft_families,
        allowed_roles=('basic_aircraft',),
        excluded_unit_ids=excluded_unit_ids,
    )
    naval_units = select_tier_one_unit_variants(
        random.Random(f'{seed}:shop-tier-one-naval'),
        requested_ids,
        families=families,
        allowed_roles=TIER_ONE_NAVAL_ROLES,
        excluded_unit_ids=excluded_unit_ids,
    )
    return tuple(dict.fromkeys((*ground_units, *aircraft_units, *naval_units)))


def shop_starter_defense_ids(
    *, seed, starting_defense_ids, faction_filter, excluded_unit_ids=()
):
    """Resolve one seeded Shop defense identity per defense role."""
    return select_tier_one_defense_variants(
        random.Random(f'{seed}:shop-tier-one-defenses'),
        starting_defense_ids,
        families=_starter_families(faction_filter),
        excluded_unit_ids=excluded_unit_ids,
    )


def active_shop_starter_unit_ids(run):
    if run is None:
        return ()
    return shop_starter_unit_ids(
        seed=run.seed,
        starting_unit_ids=run.starting_unit_ids,
        faction_filter=(
            run.reward_settings.get('shop_faction_filter')
            or run.campaign_filter
        ),
        excluded_unit_ids=run.reward_settings.get(
            'excluded_unit_access_ids', ()
        ),
    )


def active_shop_starter_defense_ids(run):
    if run is None:
        return ()
    # Older runs incorrectly used the ground-only GDI RPG tower for the AA
    # starter role. Repair starter access without changing purchased unlocks.
    starting_defenses = tuple(
        'GACSAM' if str(unit_id).upper() == 'GAROCK' else unit_id
        for unit_id in run.starting_defense_ids
    )
    return shop_starter_defense_ids(
        seed=run.seed,
        starting_defense_ids=starting_defenses,
        faction_filter=(
            run.reward_settings.get('shop_faction_filter')
            or run.campaign_filter
        ),
        excluded_unit_ids=run.reward_settings.get(
            'excluded_unit_access_ids', ()
        ),
    )


def active_shop_permanent_buffs(run, *, delivery_unit_ids=()):
    """Activate frozen permanent buffs when their unit or power is acquired."""
    from .permanent import active_permanent_buffs
    if run is None:
        return ()
    return active_permanent_buffs(run, (
        *active_shop_starter_unit_ids(run),
        *active_shop_starter_defense_ids(run),
        *shop_always_available_unit_ids(),
        *delivery_unit_ids,
    ))


def active_shop_reward_ids(run):
    """Return canonical reward IDs selected or purchased for this run."""
    if run is None:
        return ()
    reward_ids = [
        *run.selected_permanent_units,
        *run.random_starting_unit_unlocks,
        *run.permanent_power_unlocks_snapshot,
        *ap_automatic_reward_ids(run.ap_entitlements_snapshot),
        *(buff.reward_id for buff in active_shop_permanent_buffs(run)),
        *(purchase.reward_id for purchase in run.run_purchases),
        *(buff.reward_id for buff in run.run_buffs),
        *(buff.reward_id for buff in run.starting_draft_buffs),
    ]
    return tuple(dict.fromkeys(str(reward_id) for reward_id in reward_ids))


def active_shop_rewards(run):
    """Return canonical launch rewards, preserving purchased stack counts."""
    if run is None:
        return ()
    reward_ids = [
        *run.selected_permanent_units,
        *run.random_starting_unit_unlocks,
        *run.permanent_power_unlocks_snapshot,
    ]
    active_access = set(reward_ids)
    for reward_id in ap_automatic_reward_ids(run.ap_entitlements_snapshot):
        entry = catalogue_entry(canonical_reward_for_id(reward_id))
        if entry is not None and entry.reward_type in {
            ShopRewardType.UNIT_ACCESS,
            ShopRewardType.POWER_ACCESS,
        }:
            if entry.reward_id in active_access:
                continue
            active_access.add(entry.reward_id)
        reward_ids.append(reward_id)
    for buff in active_shop_permanent_buffs(run):
        reward_ids.extend([buff.reward_id] * buff.stacks)
    for purchase in run.run_purchases:
        reward_ids.extend([purchase.reward_id] * purchase.quantity)
    for buff in run.run_buffs:
        reward_ids.extend([buff.reward_id] * buff.stacks)
    for buff in run.starting_draft_buffs:
        reward_ids.extend([buff.reward_id] * buff.stacks)
    return tuple(canonical_reward_for_id(reward_id) for reward_id in reward_ids)


def run_reward_price_stacks(run, entry, active_stacks):
    """Price unit upgrades from purchases made with this run's budget."""
    if entry.reward_type is not ShopRewardType.UNIT_BUFF:
        return active_stacks
    return sum(
        buff.stacks for buff in run.run_buffs
        if canonical_reward_for_id(buff.reward_id).get('name') == entry.reward_id
    )


def permanent_buff_snapshot(
    profile,
    *,
    selected_unit_reward_ids=(),
    permanent_power_reward_ids=(),
    starter_tech_ids=(),
):
    """Keep permanent buffs for core units and access selected next run."""
    active_tech_ids = {
        str(tech_id).upper() for tech_id in starter_tech_ids if str(tech_id)
    }
    active_tech_ids.update(shop_always_available_unit_ids())
    active_tech_ids.update(tech_ids_for_rewards(
        canonical_reward_for_id(reward_id)
        for reward_id in selected_unit_reward_ids
    ))
    active_power_ids = {
        entry.target_id
        for reward_id in permanent_power_reward_ids
        for entry in [catalogue_entry(canonical_reward_for_id(reward_id))]
        if entry is not None
        and entry.reward_type is ShopRewardType.POWER_ACCESS
    }
    return tuple(
        item for item in profile.permanent_buffs
        if (
            (entry := catalogue_entry(canonical_reward_for_id(item.reward_id)))
            is not None
            and (
                (
                    entry.reward_type is ShopRewardType.UNIT_BUFF
                    and (
                        entry.target_id in active_tech_ids
                        or canonical_reward_for_id(item.reward_id).get('global_buff')
                    )
                )
                or (
                    entry.reward_type is ShopRewardType.POWER_BUFF
                    and entry.target_id in active_power_ids
                )
            )
        )
    )


def active_shop_tech_ids(run):
    if run is None:
        return ()
    tech_ids = set(active_shop_starter_unit_ids(run))
    tech_ids.update(active_shop_starter_defense_ids(run))
    tech_ids.update(shop_always_available_unit_ids())
    rewards = [
        canonical_reward_for_id(reward_id)
        for reward_id in active_shop_reward_ids(run)
    ]
    tech_ids.update(tech_ids_for_rewards(rewards))
    return tuple(sorted(tech_ids))


def active_shop_power_ids(run):
    power_ids = set()
    for reward_id in active_shop_reward_ids(run):
        reward = canonical_reward_for_id(reward_id)
        power_id = str(reward.get('superweapon') or '').upper()
        if power_id and reward.get('kind') != 'buff':
            power_ids.add(power_id)
    return tuple(sorted(power_ids))
