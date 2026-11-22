# SPDX-License-Identifier: MIT
# Copyright (c) 2015-2026 Andrii Andrushchyshyn

import json
import struct

from BattleReplay import BattleReplay
from battle_results import g_config as battle_results_config
from gui.shared.personality import ServicesLocator
from gui.app_loader.settings import APP_NAME_SPACE
from gui.battle_results.service import BattleResultsService
from gui.lobby_context import LobbyContext
from gui.Scaleform.daapi.view.lobby.user_cm_handlers import AppealCMHandler, USER
from gui.Scaleform.framework.managers.loaders import SFViewLoadParams
from gui.Scaleform.locale.MENU import MENU
from gui.shared.utils.requesters.ItemsRequester import ItemsRequester
from soft_exception import SoftException
from ValueReplay import ValueReplay as op, ValueReplayConnector

from .lang import l10n
from .utils import override, safeImport, getParentWindow, getLogger
from ._constants import  REPLAYS_MANAGER_WINDOW_ALIAS, REPLAYS_MANAGER_UPLOADER_ALIAS

logger = getLogger(__name__)

# normal client codebase
_EconomicsRecordsChains = safeImport('gui.battle_results.reusable.personal', '_EconomicsRecordsChains')

# waffantrager event codebase
if not _EconomicsRecordsChains:
	_EconomicsRecordsChains = safeImport('gui.battle_results.reusable.economics', '_EconomicsRecordsChains')

# WoT 1.25.1 codebase
if not _EconomicsRecordsChains:
	_EconomicsRecordsChains = safeImport('gui.battle_results.reusable.economics_records', 'EconomicsRecordsChains')

if not _EconomicsRecordsChains:
	raise SoftException('cant import EconomicsRecordsChains')

__all__ = ()

def showManager():
	"""fire load popover view on button click"""
	app = ServicesLocator.appLoader.getApp(APP_NAME_SPACE.SF_LOBBY)
	if not app:
		return
	app.loadView(SFViewLoadParams(REPLAYS_MANAGER_WINDOW_ALIAS, parent=getParentWindow()))

def showUploader():
	"""fire load popover view on button click"""
	app = ServicesLocator.appLoader.getApp(APP_NAME_SPACE.SF_LOBBY)
	if not app:
		return
	app.loadView(SFViewLoadParams(REPLAYS_MANAGER_UPLOADER_ALIAS, parent=getParentWindow()))

@override(BattleReplay, 'getAutoStartFileName')
def getAutoStartFileName(baseMethod, baseObject):
	from . import g_controllers
	replay_filename = g_controllers.player.getReplayFileName()
	return replay_filename or baseMethod(baseObject)

# context menu fixes
@override(LobbyContext, 'getPlayerFullName')
def getPlayerFullName(baseMethod, baseObject, pName, clanInfo=None, clanAbbrev=None, regionCode=None, pDBID=None):
	if clanAbbrev:
		clanAbbrev = str(clanAbbrev)
	return baseMethod(baseObject, str(pName), clanInfo, clanAbbrev, regionCode, pDBID)

@override(ItemsRequester, 'getItemByCD')
def getItemByCD(baseMethod, baseObject, *a, **kw):
	try:
		return baseMethod(baseObject, *a, **kw)
	except:
		return 0

@override(AppealCMHandler, 'getOptions')
def getOptions(baseMethod, baseObject, ctx=None):
	if baseObject.prbDispatcher:
		return baseMethod(baseObject, ctx) or []
	return [
		baseObject._makeItem(USER.COPY_TO_CLIPBOARD, MENU.contextmenu(USER.COPY_TO_CLIPBOARD)),
		baseObject._makeItem(USER.VEHICLE_INFO, MENU.contextmenu(USER.VEHICLE_INFO))
	]

# modsListApi
g_modsListApi = None
try:
	from gui.modsListApi import g_modsListApi
except ImportError:
	logger.error('modsListApi not installed')
if g_modsListApi:
	g_modsListApi.addModification(id='rmanager', name=l10n('modsListApi.name'), enabled=True,
		description=l10n('modsListApi.description'), icon='gui/maps/rmanager/modsListApi.png',
		callback=showManager, login=True, lobby=True)

# Data Collect
g_dataCollector = None
try:
	from .data_collector import g_dataCollector
except ImportError:
	logger.error('datacollector broken')
if g_dataCollector:
	from gui.mods.mod_rmanager import __version__
	g_dataCollector.addSoloMod('replays_manager', __version__)


# Rebuild the economy records omitted from saved battle results.
# See BattleReplay.py onBattleResultsReceived method.

def packReplay(steps):
	schema = battle_results_config['allResults']
	replay = []
	for operator, name, subIndex, coefficient in steps:
		paramIndex = schema.indexOf(name)
		coefficientIndex = schema.indexOf(coefficient) if coefficient else 0
		if not all(ValueReplayConnector._bitCoder.checkFit(slot, index)
				   for slot, index in enumerate((paramIndex, subIndex, coefficientIndex))):
			raise ValueError('Replay index does not fit for %s' % name)
		index = ValueReplayConnector.makeIndex(paramIndex, subIndex, coefficientIndex)
		replay.append(op.makeStepCompDescr(operator, index))
	return struct.pack('<H%sI' % len(replay), len(replay), *replay)

def factorSteps(results, names, includeZero=()):
	supported = battle_results_config['allResults'].names()
	return [(op.FACTOR, name, 0, None) for name in names
			if name in supported and name in results and (results[name] or name in includeZero)]

def replayEvents(results, name):
	if name not in battle_results_config['allResults'].names():
		return ()
	entries = results.get(name)
	if not isinstance(entries, (list, tuple)) or not ValueReplayConnector._bitCoder.checkFit(1, len(entries)):
		return ()
	# ValueReplayConnector scans the entire list when resolving an event by name.
	if any(not isinstance(entry, (list, tuple)) or len(entry) != 2
		   or not isinstance(entry[0], basestring) or not isinstance(entry[1], (int, long, float))
		   for entry in entries):
		return ()
	return entries

def eventSteps(results, amountList, factorList=None):
	steps = []
	for operator, name in ((op.FACTOR, factorList), (op.ADD, amountList)):
		steps.extend((operator, name, index, None) for index, _ in enumerate(replayEvents(results, name), 1))
	return steps

def genCreditsReplay(results):
	steps = [
		(op.SET, 'originalCredits', 0, None),
		(op.MUL, 'appliedPremiumCreditsFactor100', 0, None),
		(op.SUBCOEFF, 'originalCreditsPenalty', 0, 'appliedPremiumCreditsFactor100'),
		(op.SUBCOEFF, 'originalCreditsContributionOut', 0, 'appliedPremiumCreditsFactor100'),
		(op.ADDCOEFF, 'originalCreditsContributionIn', 0, 'appliedPremiumCreditsFactor100')
	]
	if results.get('originalCreditsToDraw'):
		steps.append((op.ADDCOEFF, 'originalCreditsToDraw', 0, 'appliedPremiumCreditsFactor100'))
	steps.append((op.TAG, 'subtotalCredits', 0, None))
	if results.get('premSquadCreditsFactor100'):
		steps.extend([
			(op.ADD, 'originalPremSquadCredits', 0, None),
			(op.SUBCOEFF, 'originalCreditsPenaltySquad', 0, 'premSquadCreditsFactor100'),
			(op.SUBCOEFF, 'originalCreditsContributionOutSquad', 0, 'premSquadCreditsFactor100'),
			(op.ADDCOEFF, 'originalCreditsContributionInSquad', 0, 'premSquadCreditsFactor100'),
			(op.ADDCOEFF, 'originalCreditsToDrawSquad', 0, 'premSquadCreditsFactor100')
		])
	steps.extend(factorSteps(results, (
		'wotPlusCreditsFactor100', 'boosterCreditsFactor100', 'orderCreditsFactor100',
		'referral20CreditsFactor100', 'wotPlusProBoostCreditsFactor100', 'petSystemCreditsFactor100'
	), includeZero=('wotPlusCreditsFactor100',)))
	steps.extend(eventSteps(results, 'eventCreditsList', 'eventCreditsFactor100List'))
	return packReplay(steps)

def xpBonusSteps(results, factorList=None):
	steps = []
	dailyFactor = results.get('dailyXPFactor10')
	hasDailyBonus = dailyFactor and dailyFactor != 10
	# The client folds rest bonuses into the daily multiplier.
	hasDailyStep = hasDailyBonus or (dailyFactor == 10 and any(
			name.startswith('rest_bonus') for name, _ in replayEvents(results, factorList)))
	if hasDailyStep:
		steps.append((op.MUL, 'dailyXPFactor10', 0, None))
	additionalFactor = results.get('additionalXPFactor10')
	if additionalFactor and (additionalFactor != 10 or hasDailyBonus):
		# The client neutralizes this step with 0 after a daily multiplier, or 10 otherwise.
		steps.append((op.FACTOR if hasDailyStep else op.MUL, 'additionalXPFactor10', 0, None))
	return steps

def packXPReplay(results, name, steps, optionalFactors, remainingSteps=None):
	remainingSteps = remainingSteps or []
	packed = packReplay(steps + remainingSteps)
	storedXP = results.get(name)
	if not optionalFactors or storedXP is None:
		return packed
	# The saved total reflects XP earned before applying the optional post-battle bonus.
	for candidate in (packed, packReplay(steps + optionalFactors + remainingSteps)):
		value = op(ValueReplayConnector(results), name, replay=candidate)
		if 'additionalXPFactor10' in value:
			value['additionalXPFactor10'] = 0 if 'dailyXPFactor10' in value else 10
		if value[name] == storedXP:
			return candidate
	return packed

def genXPReplay(results):
	steps = [
		(op.SET, 'originalXP', 0, None),
		(op.MUL, 'appliedPremiumXPFactor100', 0, None),
		(op.SUBCOEFF, 'originalXPPenalty', 0, 'appliedPremiumXPFactor100'),
		(op.TAG, 'subtotalXP', 0, None)
	]
	steps.extend(xpBonusSteps(results, 'eventXPFactor100List'))
	steps.extend(factorSteps(results, (
		'premiumVehicleXPFactor100', 'squadXPFactor100', 'wotPlusXPFactor100', 'boosterXPFactor100',
		'orderXPFactor100', 'referral20XPFactor100', 'playerRankXPFactor100', 'wotPlusProBoostXPFactor100'
	), includeZero=('premiumVehicleXPFactor100', 'wotPlusXPFactor100')))
	steps.extend(eventSteps(results, 'eventXPList', 'eventXPFactor100List'))
	return packReplay(steps)

def genFreeXPReplay(results):
	steps = [
		(op.SET, 'originalFreeXP', 0, None),
		(op.MUL, 'appliedPremiumXPFactor100', 0, None),
		(op.TAG, 'subtotalFreeXP', 0, None)
	]
	steps.extend(xpBonusSteps(results, 'eventFreeXPFactor100List'))
	steps.extend(factorSteps(results, (
		'wotPlusFreeXPFactor100', 'boosterFreeXPFactor100', 'orderFreeXPFactor100', 'wotPlusProBoostFreeXPFactor100'
	), includeZero=('wotPlusFreeXPFactor100',)))
	steps.extend(eventSteps(results, 'eventFreeXPList', 'eventFreeXPFactor100List'))
	return packXPReplay(results, 'freeXP', steps, factorSteps(results, ('premiumVehicleXPFactor100',)))

def genTmenXPReplay(results):
	if not all(field in results for field in ('originalTMenXP', 'appliedPremiumTmenXPFactor100', 'subtotalTMenXP')):
		return None
	steps = [
		(op.SET, 'originalTMenXP', 0, None),
		(op.MUL, 'appliedPremiumTmenXPFactor100', 0, None),
		(op.TAG, 'subtotalTMenXP', 0, None)
	]
	steps.extend(xpBonusSteps(results))
	steps.extend(factorSteps(results, (
		'premiumVehicleXPFactor100', 'wotPlusCrewXPFactor100'
	), includeZero=('premiumVehicleXPFactor100', 'wotPlusCrewXPFactor100')))
	remainingSteps = factorSteps(results, ('boosterTMenXPFactor100', 'orderTMenXPFactor100', 'wotPlusProBoostCrewXPFactor100'))
	remainingSteps.extend(eventSteps(results, 'eventTMenXPList', 'eventTMenXPFactor100List'))
	# Combat XP boosters can contribute to crew XP alongside crew-specific boosters.
	return packXPReplay(results, 'tmenXP', steps, factorSteps(results, ('boosterXPFactor100',)), remainingSteps)

def genGoldReplay(results):
	steps = [(op.SET, 'originalGold', 0, None)]
	if 'subtotalGold' in results and replayEvents(results, 'eventGoldFactor100List'):
		steps.append((op.TAG, 'subtotalGold', 0, None))
		steps.extend(eventSteps(results, 'eventGoldList', 'eventGoldFactor100List'))
	else:
		steps.extend(eventSteps(results, 'eventGoldList'))
	return packReplay(steps)

def genCrystalReplay(results):
	steps = [(op.SET, 'originalCrystal', 0, None)]
	steps.extend(eventSteps(results, 'eventCrystalList'))
	return packReplay(steps)

def battle_royale_fix(results):
	if 'currencies' in results:
		if 'brcoin' in results['currencies'] and 'replay' in results['currencies']['brcoin']:
			if not results['currencies']['brcoin']['replay']:
				del results['currencies']['brcoin']
		if 'stpcoin' in results['currencies'] and 'replay' in results['currencies']['stpcoin']:
			if not results['currencies']['stpcoin']['replay']:
				del results['currencies']['stpcoin']
	return results

@override(_EconomicsRecordsChains, "addResults")
def _EconomicsRecordsChains_addResults(baseMethod, baseObject, intCD, results):
	if 'creditsReplay' in results and not results['creditsReplay']:
		results['creditsReplay'] = genCreditsReplay(results)
	if 'goldReplay' in results and not results['goldReplay']:
		results['goldReplay'] = genGoldReplay(results)
	if 'xpReplay' in results and not results['xpReplay']:
		results['xpReplay'] = genXPReplay(results)
	if 'freeXPReplay' in results and not results['freeXPReplay']:
		results['freeXPReplay'] = genFreeXPReplay(results)
	if 'tmenXPReplay' in results and not results['tmenXPReplay']:
		results['tmenXPReplay'] = genTmenXPReplay(results)
	if 'crystalReplay' in results and not results['crystalReplay']:
		results['crystalReplay'] = genCrystalReplay(results)

	results = battle_royale_fix(results)

	return baseMethod(baseObject, intCD, results)

@override(BattleResultsService, "_BattleResultsService__postStatistics")
def _postStatistics(baseMethod, baseObject, reusableInfo, result):
	from . import g_controllers
	if g_controllers.actions.skip_statistics:
		return
	return baseMethod(baseObject, reusableInfo, result)
