"""按名换魂慢速 OCR 回放。使用合成预设页、真实组件和虚拟时钟，不启动设备。"""
from unittest.mock import Mock

from dev_tools.test_switch_soul_feedback import SoulReplay, word
from module.base.ui_transition import TransitionTimeout
from module.exception import GameStuckError
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul


class SlowSoulOcrTest(SoulReplay):
    def setUp(self):
        super().setUp()
        task = self.task
        task.click_preset = Mock()
        task._select_soul_group = Mock(return_value=(3, (1102, 236, 67, 28), '分组'))
        # 在 OCR 框内画高对比度笔画。每张图在字框外有轻微底纹变化。
        panel = self.frames['named']
        panel[240:260, 1115:1160:4] = 250
        panel[294:314, 595:640:4] = 230
        for i, key in enumerate(('located', 'first', 'submit', 'pending', 'toast', 'return', 'stable')):
            frame = self.frames[key] = panel.copy()
            frame[104:112, 1110:1130, 0] += i
            frame[530:545, 605:640, 2] += i
        bar = self.frames['toast']
        bar[215:265, 500:780] = 210
        bar[220:260, 500:780] = 60
        bar[228:248, 560:720:3] = 225
        self.pages = ['located', 'located', 'first', 'submit']
        self.transitions = [('I_SOU_CLICK_PRESENT', 'pending', 'normal'),
                            ('I_UI_SURE', 'toast', 'return', 'stable')]
        self.last_frame = 0
        self.delay = dict(group=1.58, team=1.52, notice=1.34)
        self.reads = []
        self.answers = {}
        self.samples = []
        for kind, rule in (('group', task.O_SS_GROUP_NAME), ('team', task.O_SS_TEAM_NAME),
                           ('notice', task._soul_notice_ocr)):
            rule.detect_and_ocr.side_effect = lambda image, key=kind: self.read(key, image)

    def screenshot(self):
        # 0.30 秒是两次截图的最小间隔。耗时较长的 OCR 后可立即取得下一张图。
        self.clock = max(self.last_frame + 0.30, self.clock + 0.018)
        self.last_frame = self.clock
        self.assertLess(self.clock, 165)
        key = self.pages[0]
        self.samples.append((key, self.clock))
        if len(self.pages) > 1:
            self.pages.pop(0)
        self.task.device.image = self.frames[key]
        return self.task.device.image

    def tap(self, x, y, control_name):
        super().tap(x, y, control_name)
        self.clock += 0.16 if control_name == 'I_UI_SURE' else 0.12

    def read(self, kind, image):
        key = next(name for name, frame in self.frames.items() if frame is image)
        self.reads.append((kind, key))
        self.clock += self.delay[kind]
        default = {'group': [word('分组', 145)], 'team': [word('目标', 150)], 'notice': []}
        return self.answers.get((kind, key), default[kind])

    def switch(self):
        self.task.run_switch_soul_by_name('分组', '目标')

    def test_slow_ocr_observes_both_old_frames_and_rereads_after_prompt(self):
        self.switch()
        self.assertEqual([key for key, _ in self.clicks], ['I_SOU_CLICK_PRESENT', 'I_UI_SURE'])
        self.assertEqual(SwitchSoul._current_switch_soul, ('name', '分组', '目标'))
        self.assertLess(self.clock - dict(self.samples)['first'], 15)
        self.assertGreaterEqual(dict(self.samples)['stable'] - dict(self.samples)['return'], 1)
        self.assertEqual([key for kind, key in self.reads if kind == 'notice'],
                         ['pending', 'submit', 'first', 'return', 'stable'])
        for kind in ('group', 'team'):
            self.assertEqual(self.reads.count((kind, 'located')), 2)
            self.assertIn((kind, 'return'), self.reads)
            self.assertNotIn((kind, 'first'), self.reads)
            self.assertNotIn((kind, 'submit'), self.reads)

    def test_slow_ocr_new_notice_cannot_override_old_ocr_only_notice(self):
        self.answers['notice', 'first'] = [word('装备御魂成功', 115)]
        # 旧提示只能触发原有的一次同队复核，第二次仍无新提示。
        self.transitions.append(('I_SOU_CLICK_PRESENT', 'stable'))
        with self.assertRaisesRegex(TransitionTimeout, '确认装配'):
            self.switch()
        self.assertIn(('notice', 'first'), self.reads)
        self.assertEqual([key for key, _ in self.clicks],
                         ['I_SOU_CLICK_PRESENT', 'I_UI_SURE', 'I_SOU_CLICK_PRESENT'])
        self.assertGreaterEqual(self.clicks[-1][1] - self.clicks[-2][1], 2)
        self.assertEqual(SwitchSoul._current_switch_soul, '-')

    def test_unchanged_history_is_checked_once_across_two_different_dialogs(self):
        self.delay = dict(group=0.20, team=0.18, notice=0.15)
        for key, y in [('soul', 290), ('bondling', 320)]:
            frame = self.frames[key] = self.frames['normal'].copy()
            frame[267:363, 412:868] = 210
            frame[y:y + 20, 450:810:2] = 32
        self.transitions = [('I_SOU_CLICK_PRESENT', 'soul'),
                            ('I_UI_SURE', 'toast', 'return', 'bondling'),
                            ('I_UI_SURE', 'toast', 'return', 'stable')]
        self.switch()
        self.assertEqual([key for key, _ in self.clicks],
                         ['I_SOU_CLICK_PRESENT', 'I_UI_SURE', 'I_UI_SURE'])
        for key in ('submit', 'first'):
            self.assertEqual(self.reads.count(('notice', key)), 1)
        self.assertEqual(self.reads.count(('team', 'return')), 2)
        self.assertEqual(SwitchSoul._current_switch_soul, ('name', '分组', '目标'))

    def test_one_pixel_change_inside_either_name_requires_full_ocr_before_tapping(self):
        for kind, xy in [('group', (1120, 246)), ('team', (620, 310))]:
            with self.subTest(kind=kind):
                self.clock = 100.
                self.last_frame = 0
                self.pages = ['located', 'located', 'first', 'changed']
                changed = self.frames['changed'] = self.frames['submit'].copy()
                x, y = xy
                changed[y, x, 0] ^= 1
                self.answers[kind, 'changed'] = [word('已改名', 145 if kind == 'group' else 150)]
                with self.assertRaisesRegex(TransitionTimeout, '选择队伍'):
                    self.switch()
                self.assertIn((kind, 'changed'), self.reads)
                self.assertFalse(self.clicks)
                self.assertEqual(SwitchSoul._current_switch_soul, '-')

    def test_duplicate_elsewhere_in_column_invalidates_unchanged_target(self):
        self.frames['submit'][460:475, 595:640:4] = 220
        self.answers['team', 'submit'] = [word('目标', 150), word('目标', 310)]
        with self.assertRaisesRegex(GameStuckError, '重名'):
            self.switch()
        self.assertFalse(self.clicks)
        self.assertEqual(SwitchSoul._current_switch_soul, '-')

    def test_change_during_final_observation_is_not_cached(self):
        self.frames['stable'][310, 620, 1] ^= 1
        self.answers['team', 'stable'] = [word('另一队', 150)]
        with self.assertRaisesRegex(TransitionTimeout, '确认装配'):
            self.switch()
        self.assertIn(('team', 'stable'), self.reads)
        self.assertEqual(len(self.clicks), 2)
        self.assertEqual(SwitchSoul._current_switch_soul, '-')

    def test_expired_ocr_cannot_authorize_a_late_click_or_extend_deadline(self):
        self.delay['notice'] = 16
        with self.assertRaisesRegex(TransitionTimeout, '确认装配'):
            self.switch()
        self.assertEqual([key for key, _ in self.clicks], ['I_SOU_CLICK_PRESENT'])
        self.assertEqual(self.samples[-1][0], 'pending')
        self.assertEqual(SwitchSoul._current_switch_soul, '-')

    def test_do_not_launch_another_ocr_after_first_history_check_expires(self):
        self.transitions = [('I_SOU_CLICK_PRESENT', 'toast', 'stable')]
        self.delay['notice'] = 14
        with self.assertRaisesRegex(TransitionTimeout, '确认装配'):
            self.switch()
        self.assertEqual(self.reads[-1], ('notice', 'submit'))
        self.assertNotIn(('notice', 'first'), self.reads)
        self.assertEqual(len(self.clicks), 1)
        self.assertEqual(SwitchSoul._current_switch_soul, '-')
