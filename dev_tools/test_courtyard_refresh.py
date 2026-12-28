"""离线回放未知庭院经阴阳寮换肤及后续入口操作。"""
from datetime import time as clock_time
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from dev_tools.test_courtyard_panels import frame
from dev_tools import test_navigation_feedback
from module.base.timer import Timer
from module.base.ui_transition import TransitionTimeout
from module.exception import GameStuckError, TaskEnd
from tasks.BondlingFairyland.script_task import ScriptTask as Bondling
from tasks.Component.GeneralBuff.assets import GeneralBuffAssets
from tasks.ExperienceYoukai.script_task import ScriptTask as Experience
from tasks.Exploration.base import BaseExploration
from tasks.GameUi.assets import GameUiAssets as G
from tasks.GameUi.courtyard import COURTYARD_SKINS
from tasks.GameUi.courtyard_actions import CourtyardRefreshTimeout, refresh_unknown_courtyard
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_main, page_town, page_guild
from tasks.GoldYoukai.script_task import ScriptTask as Gold
from tasks.MetaDemon.script_task import ScriptTask as MetaDemon
from tasks.Orochi.script_task import ScriptTask as Orochi
from tasks.Restart.login import LoginHandler
from tasks.Restart.assets import RestartAssets as R
from tasks.RyouToppa.script_task import ScriptTask as Ryou
from tasks.SixRealms.script_task import ScriptTask as SixRealms
from tasks.WantedQuests.script_task import ScriptTask as Wanted


image = test_navigation_feedback.NavigationFeedbackTest.image
ENTER = G.I_MAIN_GOTO_GUILD.name
BACK = G.I_BACK_YELLOW.name


class CourtyardRefreshTest(unittest.TestCase):
    def setUp(self):
        self.now = 100.
        for p in (patch('tasks.base_task_parent.monotonic', side_effect=lambda: self.now),
                  patch('tasks.GameUi.game_ui.monotonic', side_effect=lambda: self.now),
                  patch('module.base.timer.time', SimpleNamespace(time=lambda: self.now))):
            p.start()
            self.addCleanup(p.stop)
        self.header = (GeneralBuffAssets.I_BUFF_1, R.I_HARVEST_MAIL_TOP_RIGHT)
        self.home = image(*self.header, G.I_MAIN_GOTO_GUILD)
        self.guild = image(G.I_CHECK_GUILD, G.I_BACK_YELLOW)
        self.known = frame(COURTYARD_SKINS[2])

    def replay(self, *pages, cls=GameUi, return_delay=0):
        task = cls.__new__(cls)
        task.interval_timer = {}
        task.config = SimpleNamespace(idle_store=Mock())
        self.actions = []
        self.times = []
        queue = list(pages)
        current = list(queue.pop(0))
        start = self.now

        def screenshot():
            self.now += .25
            self.assertLess(self.now - start, 40, '回放未退出')
            task.device.image = current[0]
            if len(current) > 1:
                current.pop(0)
            return task.device.image

        def click(x, y, control_name):
            self.assertTrue(queue, f'意外点击 {control_name}')
            if control_name == BACK:
                self.now += return_delay
            current[:] = queue.pop(0)
            self.times.append(self.now)
            self.actions.append(control_name)

        task.device = SimpleNamespace(image=current[0], click=click, app_is_running=lambda: True)
        task.screenshot = screenshot
        return task

    def test_current_page_recovers_and_uses_new_skin_for_original_destination(self):
        task = self.replay([self.home], [self.guild], [self.known], [image(G.I_CHECK_TOWN)])
        self.assertFalse(task.ui_page_appear(page_main))
        self.assertFalse(self.actions)
        self.assertTrue(task.ui_goto_page(page_town))
        self.assertEqual(self.actions, [ENTER, BACK, 'I_MAIN_GOTO_TOWN_13'])
        self.assertIs(task.ui_current, page_town)

    def test_return_from_guild_can_roll_again_but_never_claims_unknown_as_home(self):
        task = self.replay([self.guild], [self.home], [self.guild], [self.home], [self.guild], [self.known])
        task.ui_current = page_guild
        self.assertTrue(task.ui_goto(page_main))
        self.assertEqual(self.actions, [BACK, ENTER, BACK, ENTER, BACK])
        self.assertIs(task.ui_current, page_main)

    def test_refresh_failure_during_navigation_cannot_be_ignored_as_false(self):
        task = self.replay([self.guild], [self.home], *([[self.guild], [self.home]] * 3))
        task.ui_current = page_guild
        with self.assertRaises(CourtyardRefreshTimeout):
            task.ui_goto(page_main)
        self.assertEqual(self.actions, [BACK] + [ENTER, BACK] * 3)
        self.assertIsNone(task.ui_current)

    def test_special_navigation_discards_observation_before_refresh(self):
        task = self.replay([self.home], [self.guild], [self.known])
        self.assertFalse(task.appear_then_operate(
            G.I_MAIN_GOTO_GUILD, courtyard_target=page_guild, timeout_timer=Timer(15).start()))
        self.assertEqual(self.actions, [ENTER, BACK])

    def test_return_recheck_can_recover_after_last_navigation_frame(self):
        for cls, method in ((SixRealms, 'idle_return_to_main'),
                            (Ryou, 'immediate_suspend'), (Bondling, 'finish_bondling_sakura_exhausted')):
            with self.subTest(task=cls.__module__):
                task = self.replay([self.home], [self.guild], [self.known], cls=cls)
                task.ui_goto_page = Mock(return_value=True)
                if cls is Bondling:
                    task.set_next_run = Mock()
                    with self.assertRaises(TaskEnd):
                        task.finish_bondling_sakura_exhausted()
                    task.set_next_run.assert_called_once()
                else:
                    getattr(task, method)()
                self.assertEqual(self.actions, [ENTER, BACK])
                self.assertIs(task.ui_current, page_main)

    def test_experience_settlement_waits_for_stable_return_after_refresh(self):
        task = self.replay([self.home], [self.guild], [self.known], cls=Experience)
        task.finish_settlement()
        self.assertEqual(self.actions, [ENTER, BACK])
        self.assertIs(task.ui_current, page_main)
        self.assertGreaterEqual(self.now - self.times[-1], 1.35)

    def test_experience_refresh_does_not_renew_settlement_timeout(self):
        task = self.replay([self.home, self.known], cls=Experience)
        task.screenshot()
        start = self.now

        def late_refresh(task, remaining):
            self.assertLessEqual(remaining, 30)
            self.now = start + 29.5
            return True

        with patch('tasks.ExperienceYoukai.script_task.refresh_unknown_courtyard', late_refresh):
            with self.assertRaisesRegex(GameStuckError, '30秒'):
                task.finish_settlement()
        self.assertLessEqual(self.now - start, 30.25)
        self.assertFalse(self.actions)

    def test_disbanded_team_can_land_in_unknown_courtyard(self):
        for cls in (Orochi, Bondling):
            with self.subTest(task=cls.__module__):
                home = image(cls.I_GI_HOME, R.I_HARVEST_MAIL_TOP_RIGHT, G.I_MAIN_GOTO_GUILD)
                task = self.replay([home], [self.guild], [self.known], cls=cls)
                task.exit_room = Mock()
                self.assertFalse(task.wait_battle(clock_time(second=20)))
                self.assertEqual(self.actions, [ENTER, BACK])

    def test_exploration_exit_and_gold_settlement_recover_without_navigation(self):
        task = self.replay([self.home], [self.guild], [self.known], cls=BaseExploration)
        task.quit_explore()
        self.assertEqual(self.actions, [ENTER, BACK])
        task = self.replay([image(Gold.I_DE_WIN), self.home], [self.guild], [self.known], cls=Gold)
        task.device.stuck_record_add = Mock()
        task.device.click_record_clear = Mock()
        self.assertTrue(task.battle_wait(False))
        self.assertEqual(self.actions, [ENTER, BACK])

    def test_folded_scroll_and_paper_doll_wait_after_return(self):
        folded = image(*self.header, R.I_LOGIN_SCROOLL_CLOSE)
        receipt = image(R.I_COURTYARD_AFFAIRS_PAGE, R.I_NO_TASKS_COMPLETE)
        task = self.replay([folded], [self.home], [self.guild], [self.known], [receipt], cls=LoginHandler)
        self.assertTrue(task.courtyard_affairs())
        self.assertEqual(self.actions, [R.I_LOGIN_SCROOLL_CLOSE.name, ENTER, BACK, 'C_COURTYARD_AFFAIRS_13'])
        self.assertGreaterEqual(self.times[-1] - self.times[-2], 3)

    def test_slow_refresh_preserves_panel_and_navigation_checks(self):
        for cls, target, button in (
            (LoginHandler, image(R.I_COURTYARD_AFFAIRS_PAGE, R.I_NO_TASKS_COMPLETE), 'C_COURTYARD_AFFAIRS_13'),
            (Wanted, image(Wanted.I_WQ_PANEL), 'C_COURTYARD_WANTED_13'),
            (GameUi, image(G.I_CHECK_TOWN), 'I_MAIN_GOTO_TOWN_13'),
        ):
            with self.subTest(task=cls.__module__):
                start = self.now
                task = self.replay([self.home], [self.guild], [self.known], [target], cls=cls, return_delay=11.5)
                if cls is LoginHandler:
                    self.assertTrue(task.courtyard_affairs())
                    self.assertGreaterEqual(self.times[-1] - self.times[-2], 3)
                elif cls is Wanted:
                    task.ui_goto_page = Mock(return_value=True)
                    self.assertFalse(task.pre_work())
                else:
                    task.ui_current = page_main
                    self.assertTrue(task.ui_goto(page_town))
                self.assertEqual(self.actions, [ENTER, BACK, button])
                self.assertGreater(self.now - start, 15)

    def test_slow_refresh_cannot_extend_outer_navigation_timeout(self):
        task = self.replay([self.home], [self.guild], [self.known], return_delay=11)
        with self.assertRaises(TransitionTimeout) as caught:
            task._navigate_images(page_main, page_town, [], Timer(15).start())
        self.assertNotIsInstance(caught.exception, CourtyardRefreshTimeout)
        self.assertEqual(self.actions, [ENTER, BACK])

    def test_new_background_during_loading_cancels_refresh(self):
        task = self.replay([self.home, self.home, self.known])
        self.assertTrue(refresh_unknown_courtyard(task))
        self.assertFalse(self.actions)

    def test_login_waits_for_supported_skin_after_round_trip(self):
        task = self.replay([self.home], [self.guild], [self.known], cls=LoginHandler)
        task._handle_login()
        self.assertEqual(self.actions, [ENTER, BACK])

    def test_popup_resets_wait_and_cannot_be_clicked_through(self):
        reward = image(*self.header, G.I_MAIN_GOTO_GUILD, GameUi.I_UI_REWARD)
        task = self.replay([self.home] * 4 + [reward, self.home], [self.guild], [self.known])
        self.assertTrue(refresh_unknown_courtyard(task))
        self.assertEqual(self.actions, [ENTER, BACK])
        self.assertGreaterEqual(self.times[0], 102.5)

    def test_failed_entry_does_not_click_back_or_extend_navigation_deadline(self):
        task = self.replay([self.home], [self.home], [self.home], [self.home])
        with self.assertRaises(TransitionTimeout):
            refresh_unknown_courtyard(task, timeout=7)
        self.assertEqual(self.actions, [ENTER] * 3)
        self.assertEqual(self.now, 107)
        self.assertTrue(all(b - a >= 2 for a, b in zip(self.times, self.times[1:])))

    def test_three_unsuccessful_trips_stop(self):
        task = self.replay([self.home], *([[self.guild], [self.home]] * 3))
        with self.assertRaisesRegex(TransitionTimeout, '往返 3 次'):
            refresh_unknown_courtyard(task)
        self.assertEqual(self.actions, [ENTER, BACK] * 3)
        self.assertIsNone(task.ui_current)

    def test_back_requires_uncovered_guild_and_button(self):
        for scene in (image(G.I_BACK_YELLOW), image(G.I_CHECK_GUILD),
                      image(G.I_CHECK_GUILD, G.I_BACK_YELLOW, GameUi.I_UI_REWARD)):
            task = self.replay([self.home], [scene])
            with self.assertRaises(TransitionTimeout):
                refresh_unknown_courtyard(task, timeout=3)
            self.assertEqual(self.actions, [ENTER])

    def test_no_guild_entry_from_town_overlay_ambiguous_or_isolated_task(self):
        path = Path(__file__).parent / 'fixtures/courtyard/town_expanded_menu.png'
        town = cv2.cvtColor(cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), 1), cv2.COLOR_BGR2RGB)
        for scene in (town, self.home // 2, image(G.I_MAIN_GOTO_GUILD),
                      frame(*COURTYARD_SKINS[:2], rules=self.header + (G.I_MAIN_GOTO_GUILD,)),
                      *(image(*self.header, G.I_MAIN_GOTO_GUILD, rule)
                        for rule in (G.I_CHECK_TOWN, G.I_TOWN_GOTO_MAIN, G.I_BACK_RED,
                                     GameUi.I_UI_REWARD, GameUi.I_UI_CONFIRM))):
            task = self.replay([scene])
            self.assertFalse(refresh_unknown_courtyard(task))
            self.assertFalse(self.actions)
        self.assertFalse(refresh_unknown_courtyard(self.replay([self.home], cls=MetaDemon)))
