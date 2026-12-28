"""Replay the visible Android navigation controls without connecting to a device."""
import unittest
from unittest.mock import Mock, call, patch

import numpy as np

from module.exception import BigGodSignInError, RequestHumanTakeover
from tasks.DailyTrifles import big_god
from tasks.DailyTrifles.big_god import BigGodApp, PACKAGE


GAME = 'com.netease.onmyoji'
ENTRY = f'{PACKAGE}/.ui.activity.welcome.WelcomeInitActivity'
SWITCH = ['input', 'keyevent', 'KEYCODE_APP_SWITCH', 'KEYCODE_APP_SWITCH']


def page(body):
    return '<hierarchy>' + body.replace('<node ', f'<node package="{PACKAGE}" enabled="true" ') + '</hierarchy>'


HOME = page('''
    <node resource-id="com.netease.gl:id/home_tab_layer">
        <node content-desc="圈子" selected="true" bounds="[70,1161][154,1242]"/>
    </node>
    <node resource-id="com.netease.gl:id/custom_tab_layout">
        <node text="玩必备" selected="true" bounds="[174,42][282,108]"/>
    </node>
    <node resource-id="com.netease.gl:id/tv_board_name" text="阴阳师热榜"/>
    <node resource-id="com.netease.gl:id/cl_role">
        <node resource-id="com.netease.gl:id/tv_sign" text="签到" bounds="[448,160][532,214]"/>
    </node>
    <node resource-id="com.netease.gl:id/tools_view">
        <node resource-id="com.netease.gl:id/tv_name" text="福利充值" bounds="[404,313][484,341]"/>
        <node resource-id="com.netease.gl:id/tv_name" text="福利中心" bounds="[68,313][148,341]"/>
    </node>
''')
COMMUNITY = HOME.replace('text="玩必备" selected="true"', 'text="玩必备" selected="false"')
SIGNED = HOME.replace('text="签到"', 'text="已签"')
POPUP = page('<node text="签到成功"/><node text="去看视频得御行达摩碎片"/>')
WELFARE = page('''
    <node class="android.webkit.WebView">
        <node text="阴阳师福利中心"/>
        <node resource-id="welfareHeader"/>
        <node text="签到" clickable="true" bounds="[558,780][691,844]"/>
        <node text="领取" clickable="true" bounds="[196,510][328,575]"/>
        <node bounds="[0,394][720,1280]">
            <node text="福利中心"/>
            <node scrollable="true" bounds="[0,511][720,1280]">
                <node resource-id="task-itemA" bounds="[30,511][690,643]">
                    <node text="每周启动游戏3天礼包"/>
                    <node text="领取" clickable="true" bounds="[558,526][690,591]"/>
                    <node text="3/3"/>
                </node>
                <node resource-id="task-itemB" bounds="[30,735][690,868]">
                    <node text="累计启动游戏100天礼包"/>
                    <node text="领取" clickable="true" bounds="[558,750][690,814]"/>
                    <node text="100/100"/>
                </node>
            </node>
        </node>
    </node>
''')


class BigGodAppTest(unittest.TestCase):
    def setUp(self):
        self.clock = 0
        clock = patch.object(big_god, 'time')
        mock_time = clock.start()
        self.addCleanup(clock.stop)
        mock_time.monotonic.side_effect = lambda: self.clock
        mock_time.sleep.side_effect = self.sleep
        self.focus = GAME
        self.component = ENTRY
        self.launch_result = 'Starting: Intent'
        self.device = Mock(package=GAME)
        self.device.adb_shell.side_effect = self.shell
        self.device.app_is_alive.side_effect = lambda package_name=None: package_name != PACKAGE
        self.device.u2.dump_hierarchy.return_value = SIGNED
        self.image = np.full((1280, 720, 3), 250, dtype=np.uint8)
        self.image[526:591, 558:690] = (73, 73, 255)
        self.image[750:814, 558:690] = (73, 73, 255)
        self.device.u2.screenshot.return_value = self.image
        self.app = BigGodApp(self.device)
        self.starts = []
        self.switches = 0

    def replay(self, *frames):
        # Repeat the final screen to exercise timeouts and guard against repeated submissions.
        queue = iter(frames)
        self.device.u2.dump_hierarchy.side_effect = lambda **kwargs: next(queue, frames[-1])

    def sleep(self, seconds):
        self.clock += seconds

    def shell(self, args, timeout=10):
        if args == ['dumpsys', 'window']:
            return f'mCurrentFocus=Window{{abc u0 {self.focus}/.Main}}'
        if args[:3] == ['cmd', 'package', 'resolve-activity']:
            self.assertEqual(args[-1], PACKAGE)
            return 'priority=0\n' + self.component
        if args == ['pm', 'path', PACKAGE]:
            return self.path
        if args[:2] == ['am', 'start']:
            self.starts.append(args)
            if self.launch_result == 'Starting: Intent':
                self.focus = PACKAGE
            return self.launch_result
        if args == SWITCH:
            self.switches += 1
            self.focus = GAME
            return ''
        raise AssertionError(f'Unexpected device command: {args}')

    def test_launcher_and_navigation_use_stable_controls_once(self):
        other = COMMUNITY.replace('selected="true"', 'selected="false"')
        moving = SIGNED.replace('[68,313][148,341]', '[69,313][149,341]')
        self.replay(other, other, COMMUNITY, COMMUNITY, HOME, HOME, HOME, POPUP, POPUP, POPUP,
                    moving, SIGNED, SIGNED, SIGNED, WELFARE)
        with patch.object(big_god, 'sign_popup_close', return_value=(359, 945)):
            self.app.sign_in()
        self.assertEqual(len(self.starts), 1)
        self.assertEqual(self.starts[0][-2:], ['-n', ENTRY])
        self.device.app_start_adb.assert_not_called()
        self.assertEqual(self.device.u2.click.call_args_list, [
            call(112, 1201), call(228, 75), call(490, 187), call(359, 945), call(108, 327), call(624, 558)])
        self.assertEqual(self.device.package, GAME)
        self.assertEqual(self.focus, GAME)
        self.assertEqual(self.switches, 1)
        self.device.app_stop_adb.assert_called_once_with(package_name=PACKAGE)
        self.device.app_start.assert_not_called()
        self.device.app_stop.assert_not_called()

    def test_update_precedes_background_and_has_its_own_close_action(self):
        clear = (False, None)
        popup = (True, (360, 948))
        # The community tab is still exposed during loading and while the dialog fades out.
        frames = [clear, (True, None), (True, (360, 943)), popup, popup, popup, popup]
        self.replay(*([COMMUNITY] * len(frames)), COMMUNITY, COMMUNITY, HOME, HOME, POPUP, POPUP,
                    SIGNED, SIGNED, WELFARE, WELFARE)
        inputs = []
        self.device.u2.click.side_effect = lambda x, y: inputs.append((self.device.u2.dump_hierarchy.call_count, x, y))
        with patch.object(big_god, 'update_panel', side_effect=frames + [clear] * 10), \
                patch.object(big_god, 'sign_popup_close', return_value=(359, 945)):
            self.app.sign_in()
        self.assertEqual(inputs, [(5, 360, 948), (9, 228, 75), (11, 490, 187), (13, 359, 945),
                                  (15, 108, 327), (17, 624, 558)])
        self.assertEqual(self.device.u2.screenshot.call_count, self.device.u2.dump_hierarchy.call_count)
        self.assertEqual(self.focus, GAME)

    def test_update_text_alone_blocks_underlying_controls(self):
        blocked = COMMUNITY.replace('</hierarchy>', f'<node package="{PACKAGE}" text="立即更新" '
                                    'clickable="true" bounds="[179,739][542,811]"/></hierarchy>')
        self.replay(blocked, blocked, COMMUNITY, COMMUNITY, SIGNED, SIGNED, WELFARE)
        self.device.u2.screenshot.side_effect = [self.image, self.image, None, None] + [self.image] * 4
        self.app.sign_in()
        self.assertEqual(self.device.u2.click.call_args_list, [call(108, 327), call(624, 558)])

    def test_late_update_does_not_skip_or_repeat_welfare_entry(self):
        self.replay(SIGNED, SIGNED, WELFARE)
        clear = (False, None)
        with patch.object(big_god, 'update_panel', side_effect=[clear] * 2 + [(True, (360, 948))] * 3 + [clear] * 2):
            self.app.sign_in()
        self.assertEqual(self.device.u2.click.call_args_list, [call(108, 327), call(360, 948), call(624, 558)])

    def test_stalled_update_never_repeats_or_operates_underneath(self):
        self.replay(WELFARE)
        with patch.object(big_god, 'update_panel', return_value=(True, (360, 948))):
            with self.assertRaisesRegex(BigGodSignInError, '等待大神更新弹窗消失'):
                self.app.sign_in()
        self.device.u2.click.assert_called_once_with(360, 948)
        self.device.u2.press.assert_not_called()
        self.assertLess(self.clock, 50)
        self.assertEqual(self.focus, GAME)

    def test_relogin_blocks_background_until_both_steps_then_signs_and_claims(self):
        prompt = ('relogin', (525, 711))
        login = ('login', (360, 1063))
        panels = [prompt, None, prompt, prompt, prompt, None, None, login, login, login, None, None]
        self.replay(*([HOME] * len(panels)), POPUP, POPUP, SIGNED, SIGNED, WELFARE)
        with patch.object(big_god, 'login_panel', side_effect=panels), \
                patch.object(big_god, 'sign_popup_close', return_value=(359, 945)):
            self.app.sign_in()
        self.assertEqual(self.device.u2.click.call_args_list, [
            call(525, 711), call(360, 1063), call(490, 187), call(359, 945), call(108, 327), call(624, 558)])
        self.assertEqual(self.focus, GAME)

    def test_login_alone_or_stalled_never_repeats_or_taps_home(self):
        prompt = ('relogin', (525, 711))
        login = ('login', (360, 1063))
        for frames, expected in [
            ([login], []), ([prompt], [call(525, 711)]),
            ([prompt, prompt, None], [call(525, 711)]),
            ([prompt, prompt, login], [call(525, 711), call(360, 1063)]),
        ]:
            with self.subTest(frames=frames):
                self.device.u2.click.reset_mock()
                queue = iter(frames)
                with patch.object(big_god, 'login_panel', side_effect=lambda image: next(queue, frames[-1])):
                    with self.assertRaisesRegex(BigGodSignInError, '超时'):
                        self.app.sign_in()
                self.assertEqual(self.device.u2.click.call_args_list, expected)
                self.assertEqual(self.focus, GAME)

    def test_partial_login_controls_block_background_navigation(self):
        overlay = page('<node text="您的账号已在其他设备登录"/><node text="重新登录"/>')
        blocked = SIGNED.replace('</hierarchy>', overlay.removeprefix('<hierarchy>'))
        self.replay(blocked, blocked, COMMUNITY, COMMUNITY, SIGNED, SIGNED, WELFARE)
        with patch.object(big_god, 'login_panel', return_value=None):
            self.app.sign_in()
        self.assertEqual(self.device.u2.click.call_args_list, [call(228, 75), call(108, 327), call(624, 558)])

    def test_signed_and_content_changes_still_submit_only_first_row(self):
        other = WELFARE.replace('每周启动游戏3天礼包', '每日奖励').replace('3/3', '今天')
        other = other.replace('task-itemA', 'task-itemNew')
        self.replay(SIGNED, SIGNED, WELFARE, other, other, WELFARE)
        self.app.sign_in()
        self.assertEqual(self.device.u2.click.call_args_list, [call(108, 327), call(624, 558)])
        self.assertEqual(self.device.u2.dump_hierarchy.call_count, 5)

    def test_changed_layout_uses_live_first_button_without_title_or_counter(self):
        changed = WELFARE.replace('每周启动游戏3天礼包', '').replace('3/3', '')
        changed = changed.replace('[558,526][690,591]', '[496,517][624,582]')
        self.image[517:582, 496:624] = (73, 73, 255)
        self.replay(SIGNED, SIGNED, changed)
        self.app.sign_in()
        self.assertEqual(self.device.u2.click.call_args_list, [call(108, 327), call(560, 549)])

    def test_stale_welfare_is_exited_before_signed_check(self):
        self.replay(WELFARE, WELFARE, WELFARE, SIGNED, SIGNED, WELFARE)
        self.app.sign_in()
        self.device.u2.press.assert_called_once_with('back')
        self.assertEqual(self.device.u2.click.call_args_list, [call(108, 327), call(624, 558)])

    def test_already_claimed_or_disabled_first_row_never_falls_through(self):
        for status in ('已领取', '已完成', '去领取', '已领', '领取'):
            with self.subTest(status=status):
                self.device.u2.click.reset_mock()
                xml = WELFARE.replace('text="领取" clickable="true" bounds="[558,526]',
                                      f'text="{status}" clickable="true" bounds="[558,526]')
                if status == '领取':
                    # Like the screenshot, a disabled pale pink button can still have clickable="true".
                    self.image[526:591, 558:690] = (162, 162, 255)
                self.replay(SIGNED, SIGNED, xml)
                self.app.sign_in()
                self.device.u2.click.assert_called_once_with(108, 327)

    def test_missing_clipped_or_ambiguous_first_row_never_clicks_second(self):
        for xml in (WELFARE.replace('[30,511]', '[30,155]'),
                    WELFARE.replace('task-itemA', 'loading'),
                    WELFARE.replace('[558,526]', '[558,720]'),
                    WELFARE.replace('text="3/3"', 'text="领取"'),
                    WELFARE.replace('welfareHeader', 'loading')):
            with self.subTest(xml=xml[:35]):
                self.device.u2.click.reset_mock()
                self.replay(SIGNED, SIGNED, xml)
                with self.assertRaisesRegex(BigGodSignInError, '超时'):
                    self.app.sign_in()
                self.device.u2.click.assert_called_once_with(108, 327)

    def test_sign_in_requires_dialog_close_and_signed_status(self):
        for point, last in ((None, SIGNED), ((359, 945), HOME)):
            with self.subTest(point=point), patch.object(big_god, 'sign_popup_close', return_value=point):
                self.device.u2.click.reset_mock()
                self.replay(HOME, HOME, POPUP, POPUP, last)
                with self.assertRaisesRegex(BigGodSignInError, '超时'):
                    self.app.sign_in()
                self.assertEqual(self.device.u2.click.call_args_list,
                                 [call(490, 187)] + ([call(359, 945)] if point else []))
                self.assertEqual(self.focus, GAME)

    def test_foreground_change_before_claim_blocks_input(self):
        self.replay(SIGNED, SIGNED, WELFARE)
        def screenshot(format):
            if self.device.u2.screenshot.call_count == 4:
                self.focus = 'com.other.app'
            return self.image
        self.device.u2.screenshot.side_effect = screenshot
        with self.assertRaises(RequestHumanTakeover):
            self.app.sign_in()
        self.device.u2.click.assert_called_once_with(108, 327)
        self.device.app_stop_adb.assert_not_called()

    def test_wrong_game_or_unknown_state_never_clicked(self):
        for xml in (HOME.replace('阴阳师热榜', '其他游戏热榜'),
                    SIGNED.replace('福利充值', '福利中心'),
                    SIGNED.replace('已签', '签到提醒'),
                    SIGNED.replace('cl_role', 'other'),
                    WELFARE.replace('welfareHeader', 'loading'),
                    WELFARE.replace('阴阳师福利中心', '福利中心'),
                    WELFARE.replace(PACKAGE, 'com.other.app')):
            with self.subTest(xml=xml[:50]):
                self.replay(xml)
                with self.assertRaisesRegex(BigGodSignInError, '超时'):
                    self.app.sign_in()
                self.device.u2.click.assert_not_called()
                self.assertEqual(self.focus, GAME)

    def test_close_cannot_leave_scheduler_on_another_package(self):
        def unexpected_switch(package_name):
            self.assertEqual(package_name, PACKAGE)
            self.assertEqual(self.focus, GAME)
            self.focus = 'com.android.launcher'
        self.device.app_stop_adb.side_effect = unexpected_switch
        self.replay(SIGNED, SIGNED, WELFARE)
        with self.assertRaisesRegex(RequestHumanTakeover, '关闭网易大神后'):
            self.app.sign_in()

    def test_missing_app_or_launcher_does_not_switch_or_target_other_package(self):
        self.component = 'com.other.app/.Fake'
        self.path = ''
        with self.assertRaisesRegex(BigGodSignInError, '未找到网易大神'):
            self.app.sign_in()
        self.device.app_start_adb.assert_not_called()
        self.path = 'package:/data/app/base.apk'
        self.device.app_start_adb.return_value = False
        with self.assertRaisesRegex(BigGodSignInError, '未找到可启动'):
            self.app.sign_in()
        self.device.app_start_adb.assert_called_once_with(package_name=PACKAGE, allow_failure=True)
        self.assertFalse(self.starts)
        self.assertEqual(self.switches, 0)

    def test_launch_error_and_unconfirmed_foreground_are_distinct(self):
        for response, expected in (('Error: Activity not started', '安卓无法启动'),
                                   ('SecurityException: Permission Denial', '启动权限'),
                                   ('Starting: Intent, waiting', '稳定进入前台')):
            with self.subTest(response=response):
                self.launch_result = response
                with self.assertRaisesRegex(BigGodSignInError, expected):
                    self.app.sign_in()
                self.device.u2.dump_hierarchy.assert_not_called()
                self.assertEqual(self.switches, 0)

    def test_ui_failure_is_sanitized_and_restores_game(self):
        self.device.u2.dump_hierarchy.side_effect = OSError('private screen data')
        with self.assertRaisesRegex(BigGodSignInError, '识别网易大神界面失败') as caught:
            self.app.sign_in()
        self.assertNotIn('private', str(caught.exception))
        self.assertEqual(self.focus, GAME)

    def test_no_game_or_failed_restore_stops_task_instead_of_starting_game(self):
        self.device.app_is_alive.side_effect = None
        self.device.app_is_alive.return_value = False
        self.replay(SIGNED, SIGNED, WELFARE)
        with self.assertRaises(RequestHumanTakeover):
            self.app.sign_in()
        self.assertEqual(self.switches, 0)
        self.assertEqual(self.focus, PACKAGE)
        self.device.app_start.assert_not_called()
        self.device.app_start_adb.assert_not_called()
        self.device.app_is_alive.return_value = True
        with patch.object(self.app, '_wait_foreground', return_value=False), self.assertRaises(RequestHumanTakeover):
            self.app._restore_game()
        self.assertEqual(self.switches, 1)

    def test_unrelated_foreground_does_not_receive_input(self):
        self.focus = 'com.other.app'
        with self.assertRaises(RequestHumanTakeover):
            self.app.sign_in()
        self.assertFalse(self.starts)
        self.assertEqual(self.switches, 0)
        self.device.u2.click.assert_not_called()


if __name__ == '__main__':
    unittest.main()
