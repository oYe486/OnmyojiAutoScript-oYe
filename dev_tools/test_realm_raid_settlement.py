"""Offline frame replay for personal realm raid settlement (no device startup)."""
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

import cv2
import numpy as np

from tasks.RealmRaid.script_task import ScriptTask


class RealmRaidSettlementTest(unittest.TestCase):
    def replay(self, frames):
        task = ScriptTask.__new__(ScriptTask)
        task.device = Mock()
        task._poll_boss_num = Mock()
        task._poll_boss_num_for = Mock()
        task.random_click_swipt = Mock()
        task.get_random_reward_action = Mock(return_value=task.C_REWARD_BOTTOM)
        state = {'index': -1, 'clicks': []}

        def screenshot():
            state['index'] += 1
            if state['index'] >= len(frames):
                self.fail('Battle did not finish at the expected settlement frame')

        def appear(asset, **kwargs):
            return any(asset is getattr(task, name) for name in frames[state['index']])

        def click(asset, **kwargs):
            if not appear(asset):
                return False
            state['clicks'].append((state['index'], asset, kwargs))
            return True

        task.screenshot = screenshot
        task.appear = appear
        task.appear_then_click = click
        return task, state

    def test_statistics_only_enters_settlement_and_claims_reward(self):
        task, state = self.replay([
            set(), {'I_REWARD_STATISTICS'}, {'I_REWARD_STATISTICS'},
            {'I_REWARD_STATISTICS'}, set(),
        ])
        self.assertTrue(task.battle_wait(False))
        self.assertEqual(len(state['clicks']), 1)
        frame, asset, kwargs = state['clicks'][0]
        self.assertEqual(frame, 3)
        self.assertIs(asset, task.I_REWARD_STATISTICS)
        self.assertIs(kwargs['action'], task.C_REWARD_BOTTOM)
        task.device.stuck_record_add.assert_called_once_with('BATTLE_STATUS_S')

    def test_real_battle_and_unknown_frames_do_not_trigger_reward_click(self):
        task, state = self.replay([
            {'I_IN_BATTLE_AUTO', 'I_IN_BATTLE_FIRE'}, set(),
            {'I_REWARD_STATISTICS'}, {'I_REWARD_STATISTICS'},
            {'I_REWARD_STATISTICS'}, set(),
        ])
        self.assertTrue(task.battle_wait(False))
        self.assertEqual([frame for frame, _, _ in state['clicks']], [4])

    def test_existing_reward_markers_still_work(self):
        for marker in ('I_REWARD', 'I_REWARD_GOLD'):
            with self.subTest(marker=marker):
                task, state = self.replay([{marker}, {marker}, {marker}, set()])
                self.assertTrue(task.battle_wait(False))
                self.assertEqual(len(state['clicks']), 1)
                self.assertIs(state['clicks'][0][1], getattr(task, marker))

    def test_failure_does_not_become_victory(self):
        task, state = self.replay([{'I_FALSE'}, {'I_FALSE'}, set()])
        self.assertFalse(task.battle_wait(False))
        self.assertEqual(len(state['clicks']), 1)
        self.assertIs(state['clicks'][0][1], task.I_FALSE)

    def test_capture_failure_is_not_swallowed(self):
        task, _ = self.replay([])
        task.screenshot = Mock(side_effect=RuntimeError('capture failed'))
        with self.assertRaisesRegex(RuntimeError, 'capture failed'):
            task.battle_wait(False)

    def test_provided_screenshots_match_and_finish_reward_flow(self):
        # Store only the reward region, excluding the chat text in the originals.
        root = Path(__file__).parent / 'fixtures' / 'realm_raid_settlement'
        for name in ('courtyard', 'dark'):
            with self.subTest(background=name):
                crop = cv2.imdecode(np.fromfile(root / (name + '.png'), dtype=np.uint8), 1)
                image = np.zeros((720, 1280, 3), dtype=np.uint8)
                image[145:635, 250:1065] = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
                task, state = self.replay([set()] * 4)
                # Matching updates template coordinates; keep shared assets untouched.
                for marker in ('I_REWARD', 'I_REWARD_GOLD', 'I_REWARD_STATISTICS'):
                    setattr(task, marker, deepcopy(getattr(task, marker)))
                self.assertTrue(task.I_REWARD.match(image))
                self.assertGreater(task.I_REWARD.max_val, 0.99)
                self.assertTrue(task.I_REWARD_GOLD.match(image))
                self.assertGreater(task.I_REWARD_GOLD.max_val, 0.98)
                self.assertFalse(task.I_REWARD_STATISTICS.match(image))

                def appear(asset, **kwargs):
                    if state['index'] == 3:
                        return False  # Reward has been dismissed.
                    return asset.match(image, threshold=kwargs.get('threshold'))

                task.appear = appear
                # replay's click closure handles the synthetic frames; use real matches here.
                def click(asset, **kwargs):
                    if not appear(asset, **kwargs):
                        return False
                    state['clicks'].append((state['index'], asset, kwargs))
                    return True

                task.appear_then_click = click
                self.assertTrue(task.battle_wait(False))
                self.assertEqual(len(state['clicks']), 1)
                self.assertIs(state['clicks'][0][1], task.I_REWARD)
                self.assertIs(state['clicks'][0][2]['action'], task.C_REWARD_BOTTOM)

    def replay_actual_transition(self, frames):
        root = Path(__file__).parent / 'fixtures' / 'realm_raid_settlement'
        images = {'transition': np.zeros((720, 1280, 3), dtype=np.uint8)}
        for name in ('victory', 'snow_reward'):
            crop = cv2.imdecode(np.fromfile(root / (name + '.png'), dtype=np.uint8), 1)
            image = np.zeros((720, 1280, 3), dtype=np.uint8)
            image[45:635] = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
            images[name] = image
        task, state = self.replay([set()] * len(frames))
        for marker in ('I_WIN', 'I_FALSE', 'I_DE_WIN', 'I_REWARD', 'I_REWARD_GOLD',
                       'I_REWARD_STATISTICS', 'I_GREED_GHOST', 'I_SOUL_FULL_ENSURE'):
            setattr(task, marker, deepcopy(getattr(task, marker)))

        def appear(asset, **kwargs):
            return asset.match(images[frames[state['index']]], threshold=kwargs.get('threshold'))

        def click(asset, **kwargs):
            if not appear(asset, **kwargs):
                return False
            state['clicks'].append((state['index'], asset, kwargs))
            return True

        task.appear, task.appear_then_click = appear, click
        self.assertTrue(task.battle_wait(False))
        return task, state['clicks']

    def test_victory_automatically_advances_to_reward(self):
        task, clicks = self.replay_actual_transition([
            'victory', 'victory', 'transition',
            'snow_reward', 'snow_reward', 'snow_reward', 'transition',
        ])
        self.assertEqual(len(clicks), 1)
        self.assertIs(clicks[0][1], task.I_REWARD)
        self.assertEqual(clicks[0][0], 5)

    def test_repeated_victory_frames_are_never_clicked(self):
        task, clicks = self.replay_actual_transition([
            'victory', 'victory', 'victory', 'transition',
            'snow_reward', 'snow_reward', 'snow_reward', 'transition',
        ])
        self.assertEqual([frame for frame, _, _ in clicks], [6])
        self.assertIs(clicks[0][1], task.I_REWARD)
        self.assertIs(clicks[0][2]['action'], task.C_REWARD_BOTTOM)

    def test_random_actions_only_run_on_recognized_battle_frames(self):
        task, state = self.replay([
            {'I_IN_BATTLE_AUTO'}, {'I_WIN'}, set(), {'I_WIN'},
            {'I_REWARD'}, {'I_REWARD'}, {'I_REWARD'}, set(),
        ])
        action_frames = []
        task.random_click_swipt.side_effect = lambda: action_frames.append(state['index'])
        self.assertTrue(task.battle_wait(True))
        self.assertEqual(action_frames, [0])
        self.assertEqual([frame for frame, _, _ in state['clicks']], [6])

    def test_victory_without_reward_does_not_report_success(self):
        task, state = self.replay([{'I_WIN'}, {'I_WIN'}])
        from module.exception import GameStuckError
        capture = task.screenshot

        def screenshot():
            if state['index'] == 1:
                raise GameStuckError('reward page did not arrive')
            capture()

        task.screenshot = screenshot
        with self.assertRaises(GameStuckError):
            task.battle_wait(True)
        self.assertEqual(state['clicks'], [])
        task.random_click_swipt.assert_not_called()

    def test_victory_advances_before_confirmation_screenshot(self):
        task, clicks = self.replay_actual_transition([
            'victory', 'snow_reward', 'snow_reward', 'snow_reward', 'transition',
        ])
        self.assertEqual(len(clicks), 1)
        self.assertIs(clicks[0][1], task.I_REWARD)


if __name__ == '__main__':
    unittest.main()
