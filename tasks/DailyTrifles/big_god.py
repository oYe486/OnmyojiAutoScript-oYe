"""通过网易大神的可见控件签到，点击福利弹窗首行一次即可领取全部可领福利。"""
import re
import time
from dataclasses import dataclass

from lxml import etree

from module.exception import BigGodSignInError, RequestHumanTakeover
from module.logger import logger
from tasks.DailyTrifles.big_god_popup import login_panel, sign_popup_close, update_panel


PACKAGE = 'com.netease.gl'
LAUNCHER = ['-a', 'android.intent.action.MAIN', '-c', 'android.intent.category.LAUNCHER']
CLOSE_UPDATE = '关闭大神更新弹窗'
RELOGIN = '点击重新登录'
LOGIN = '点击最近账号登录'
SIGN = '点击签到'
CLOSE = '关闭签到成功弹窗'
OPEN = '进入阴阳师福利中心'
CLAIM = '点击首行领取'
SKIP = '首行不可领取'
BACK = '返回玩必备确认签到'


@dataclass(frozen=True)
class _Action:
    name: str
    point: tuple[int, int] | None = None
    # 连续两次读取必须仍为同一份礼包，列表位置相同不能代表内容相同。
    identity: tuple = ()


def _one(parent, selector):
    nodes = parent.xpath(f'.//node[@package="{PACKAGE}"][{selector}]')
    return nodes[0] if len(nodes) == 1 else None


def _rect(node):
    match = re.fullmatch(r'\[(\d+),(\d+)]\[(\d+),(\d+)]', node.get('bounds', ''))
    if match:
        left, top, right, bottom = map(int, match.groups())
        if left < right and top < bottom:
            return left, top, right, bottom
    return None


def _inside(outer, inner):
    return (outer and inner and outer[0] <= inner[0] and outer[1] <= inner[1]
            and inner[2] <= outer[2] and inner[3] <= outer[3])


class BigGodApp:
    def __init__(self, device):
        self.device = device

    def _foreground(self):
        # 部分模拟器的 dumpsys window windows 没有 mCurrentFocus。
        output = self.device.adb_shell(['dumpsys', 'window'], timeout=3)
        match = re.search(r'mCurrentFocus=Window\{[^\n]*?\s([\w.]+)/', output)
        return match[1] if match else None

    def _wait_foreground(self, package, timeout):
        deadline = time.monotonic() + timeout
        matched = False
        while time.monotonic() < deadline:
            current = self._foreground()
            if current == package and matched:
                return True
            matched = current == package
            time.sleep(0.35)
        return False

    def _launch(self):
        # 仅指定包名的隐式 MAIN Intent 在部分模拟器上无法解析。使用系统返回的启动组件。
        entry = self.device.adb_shell(
            ['cmd', 'package', 'resolve-activity', '--brief', *LAUNCHER, PACKAGE], timeout=5)
        component = next((line.strip() for line in entry.splitlines()
                          if re.fullmatch(re.escape(PACKAGE) + r'/[\w.]+', line.strip())), None)
        if component:
            result = self.device.adb_shell(
                ['am', 'start', *LAUNCHER, '-f', '0x10200000', '-n', component], timeout=5)
            if 'Permission Denial' in result or 'SecurityException' in result:
                raise BigGodSignInError('安卓拒绝打开网易大神，请检查应用启动权限')
            if 'Error' in result or 'Exception' in result:
                raise BigGodSignInError('安卓无法启动网易大神的桌面入口')
        else:
            # 旧 Android 可能没有 resolve-activity，显式指定包名，不能触发游戏包自动探测。
            if not self.device.adb_shell(['pm', 'path', PACKAGE], timeout=5).startswith('package:'):
                raise BigGodSignInError('当前模拟器未找到网易大神 APP')
            if self.device.app_start_adb(package_name=PACKAGE, allow_failure=True) is False:
                raise BigGodSignInError('网易大神已安装，但未找到可启动的桌面入口')
        if not self._wait_foreground(PACKAGE, 15):
            raise BigGodSignInError('已请求打开网易大神，15 秒内未确认 APP 稳定进入前台')
        logger.info('已确认网易大神进入前台')

    def _target(self, name, node, identity=(), *, image=None):
        if node is None or node.get('enabled') != 'true':
            return _Action(f'等待{name}控件可用')
        bounds = _rect(node)
        if not bounds:
            raise BigGodSignInError(f'{name}控件坐标无效')
        x1, y1, x2, y2 = bounds
        if name in (SIGN, OPEN, CLAIM):
            # WebView 可能同时暴露浮窗背后的控件，且未达标按钮也标为 clickable。
            if (image is None or image.shape[0] <= image.shape[1]
                    or not _inside((0, 0, image.shape[1], image.shape[0]), bounds)):
                return _Action('等待竖屏截图与控件坐标一致')
            area = image[y1:y2, x1:x2]
            if name == CLAIM:
                blue, green, red = area.transpose(2, 0, 1)
                pale = (red > 215) & (green > 140) & (green < 205) & (blue > 140) & (blue < 205)
                if pale.mean() > 0.55:
                    return _Action(SKIP, identity=identity)
                if ((red > 205) & (green < 135) & (blue < 135)).mean() < 0.55:
                    return _Action('等待首行红色领取按钮')
            elif (area.min(axis=2) > 210).mean() < 0.5:
                return _Action('等待玩必备页面遮挡消失')
        return _Action(name, ((x1 + x2) // 2, (y1 + y2) // 2), identity)

    def _first_reward(self, web, image):
        # 浮窗和背后的页面都有「福利中心」。先定位弹窗列表，再取第一行，禁止先过滤按钮。
        listing = _one(web, '../node[@text="福利中心"] and node[starts-with(@resource-id,"task-item")]')
        if listing is None:
            return _Action('等待福利中心礼包列表')
        row = listing[0]
        if row.get('package') != PACKAGE or not row.get('resource-id', '').startswith('task-item'):
            return _Action('等待确认福利首行')
        viewport, bounds = _rect(listing), _rect(row)
        # 滚动后，WebView 仍会返回列表上方被裁掉的行及其可点击坐标。
        if not _inside(viewport, bounds) or bounds[1] - viewport[1] > (bounds[3] - bounds[1]) * 0.15:
            return _Action('福利列表未在顶部或首行不完整')
        # 每天的礼包内容、排序和进度格式会变。仅以首行按钮判断，不按名称或天数选行。
        identity = (row.get('resource-id'), bounds)
        buttons = row.xpath('.//node[@package=$pkg and (@text="领取" or @text="已领取" or '
                            '@text="已完成" or @text="去领取" or @text="已领")]', pkg=PACKAGE)
        if len(buttons) != 1 or not _inside(bounds, _rect(buttons[0])):
            return _Action('等待确认首行领取状态')
        button = buttons[0]
        if (button.get('text') != '领取' or button.get('enabled') == 'false'
                or button.get('clickable') == 'false'):
            return _Action(SKIP, identity=identity + (button.get('text'),))
        if button.get('clickable') != 'true':
            return _Action('等待首行领取按钮可点击')
        return self._target(CLAIM, button, identity, image=image)

    def _page_action(self, root, sent):
        def find(selector):
            return _one(root, selector)

        # 更新弹窗可能延迟出现，控件树仍能看到底层入口。所有判断复用本轮的新截图。
        image = self.device.u2.screenshot(format='opencv')
        if image is None or image.ndim != 3 or image.shape[0] <= image.shape[1]:
            return _Action('等待大神竖屏截图')
        updating, point = update_panel(image)
        if updating or root.xpath('.//node[@package=$pkg and (@text="立即更新" '
                                  'or @text="在Wi-Fi环境下自动更新" '
                                  'or translate(normalize-space(@text), " !！", "")="发现新版本")]', pkg=PACKAGE):
            if CLOSE_UPDATE in sent:
                return _Action('等待大神更新弹窗消失')
            return _Action(CLOSE_UPDATE, point) if point else _Action('等待确认大神更新弹窗及底部叉号')

        # 登录浮层可能仍暴露底层圈子控件。只允许从异地登录提示进入最近账号登录。
        if SIGN not in sent and OPEN not in sent and CLOSE not in sent:
            panel = login_panel(image)
            if panel:
                kind, point = panel
                if kind == 'relogin' and RELOGIN not in sent and point:
                    return _Action(RELOGIN, point)
                if kind == 'login' and RELOGIN in sent and LOGIN not in sent and point:
                    return _Action(LOGIN, point)
                return _Action('等待大神登录页面更新')
            if RELOGIN in sent and LOGIN not in sent:
                return _Action('等待最近账号登录按钮')
            if root.xpath('.//node[@package=$pkg and (@text="您的账号已在其他设备登录" '
                          'or @text="重新登录" or @text="其他账号")]', pkg=PACKAGE):
                return _Action('等待确认大神登录弹窗')

        # 签到后底层文字可能先变为「已签」，必须先处理图三，不能穿透弹窗。
        if (SIGN in sent and CLOSE not in sent) or find('@text="签到成功"') is not None:
            point = sign_popup_close(image)
            return _Action(CLOSE, point) if point else _Action('等待签到成功弹窗及底部叉号')

        title = find('@text="阴阳师福利中心" and ancestor::node[@class="android.webkit.WebView"]')
        if title is not None:
            web = title.xpath('ancestor::node[@class="android.webkit.WebView"][1]')[0]
            if _one(web, '@resource-id="welfareHeader"') is None:
                return _Action('等待福利页加载')
            if OPEN not in sent:
                # 上次留在图五，不能直接领取或据此认定今天已签。
                return _Action(BACK)
            return self._first_reward(web, image)
        if OPEN in sent:
            return _Action('等待阴阳师福利中心')

        if find('@resource-id="com.netease.gl:id/iv_cover"') is not None:
            return self._target('关闭首页广告', find(
                '@resource-id="com.netease.gl:id/iv_close" and @clickable="true" '
                'and ../node[@resource-id="com.netease.gl:id/iv_cover"]'))

        tab = find('@content-desc="圈子" and ancestor::node[@resource-id="com.netease.gl:id/home_tab_layer"]')
        if tab is None or tab.get('selected') not in ('true', 'false'):
            return _Action('等待大神首页，请确认已登录')
        if tab.get('selected') == 'false':
            return self._target('进入圈子', tab)
        tools = find('@text="玩必备" and ancestor::node[@resource-id="com.netease.gl:id/custom_tab_layout"]')
        if tools is None or tools.get('selected') not in ('true', 'false'):
            return _Action('等待圈子「玩必备」入口')
        if tools.get('selected') == 'false':
            return self._target('进入玩必备', tools)
        if find('@resource-id="com.netease.gl:id/tv_board_name" and @text="阴阳师热榜"') is None:
            return _Action('未确认阴阳师圈子，请在大神中切换至阴阳师')
        status = find('@resource-id="com.netease.gl:id/tv_sign" '
                      'and ancestor::node[@resource-id="com.netease.gl:id/cl_role"]')
        if status is None:
            return _Action('等待角色栏签到状态')
        if status.get('text') == '签到' and SIGN not in sent and CLOSE not in sent:
            return self._target(SIGN, status, image=image)
        if status.get('text') not in ('已签', '已签到'):
            return _Action('等待角色栏显示已签')
        return self._target(OPEN, find(
            '@resource-id="com.netease.gl:id/tv_name" and @text="福利中心" '
            'and ancestor::node[@resource-id="com.netease.gl:id/tools_view"]'), image=image)

    def _sign_and_claim(self):
        deadline = time.monotonic() + 45
        sent = set()
        previous = None
        action = _Action('等待大神首页')
        while time.monotonic() < deadline:
            guard = getattr(self.device, 'activity_guard', None)
            if guard is not None:
                guard.tick()
            current = self._foreground()
            if not current:
                previous = None
                time.sleep(0.4)
                continue
            if current != PACKAGE:
                raise BigGodSignInError('网易大神已离开前台，停止操作')
            xml = self.device.u2.dump_hierarchy(compressed=False)
            root = etree.fromstring(xml.encode('utf-8'), parser=etree.XMLParser(resolve_entities=False))
            action = self._page_action(root, sent)
            if time.monotonic() >= deadline:
                break
            if action == previous and action.name not in sent:
                if action.name == SKIP:
                    logger.info('福利中心首行已完成或不可领取，结束本次操作')
                    return
                if action.point or action.name == BACK:
                    if self._foreground() != PACKAGE:
                        raise BigGodSignInError('操作前未确认网易大神在前台，停止操作')
                    logger.info(f'网易大神：{action.name}')
                    if action.name == BACK:
                        self.device.u2.press('back')
                    else:
                        self.device.u2.click(*action.point)
                    sent.add(action.name)
                    if action.name == CLAIM:
                        logger.info('已点击首行「领取」，本次领取只提交一次')
                        return
            previous = action
            time.sleep(0.4)
        raise BigGodSignInError(f'网易大神操作超时（{action.name}）')

    def _restore_game(self):
        try:
            deadline = time.monotonic() + 3
            current = self._foreground()
            while not current and time.monotonic() < deadline:
                time.sleep(0.35)
                current = self._foreground()
            if current == self.device.package and self._wait_foreground(self.device.package, 3):
                return
            if current == PACKAGE and self.device.app_is_alive():
                # 双击最近任务仅切回上一个应用，不调用游戏启动或重启流程。
                self.device.adb_shell(['input', 'keyevent', 'KEYCODE_APP_SWITCH', 'KEYCODE_APP_SWITCH'], timeout=3)
                if self._wait_foreground(self.device.package, 6):
                    logger.info('已确认阴阳师恢复前台')
                    return
        except Exception as exc:
            raise RequestHumanTakeover('切回阴阳师时设备通信失败，停止后续导航') from exc
        raise RequestHumanTakeover('未能确认阴阳师恢复前台，停止后续导航，请检查模拟器')

    def _close_app(self):
        # 直接结束前台 APP 可能掉到安卓桌面。先切回游戏，再只关闭已退到后台的大神。
        try:
            self.device.app_stop_adb(package_name=PACKAGE)
            if self.device.app_is_alive(package_name=PACKAGE):
                raise BigGodSignInError('网易大神仍在运行，未能确认关闭')
            logger.info('已关闭网易大神')
        except (BigGodSignInError, RequestHumanTakeover):
            raise
        except Exception as exc:
            raise BigGodSignInError(f'关闭网易大神失败（{type(exc).__name__}）') from exc
        finally:
            try:
                restored = self._wait_foreground(self.device.package, 3)
            except Exception as exc:
                raise RequestHumanTakeover('关闭网易大神后前台检查失败，停止后续导航') from exc
            if not restored:
                raise RequestHumanTakeover('关闭网易大神后未确认阴阳师在前台，停止后续导航')

    def sign_in(self):
        """完成 APP 内的操作并恢复游戏前台，随后由日常奖励进入曜。"""
        if not self._wait_foreground(self.device.package, 3):
            raise RequestHumanTakeover('打开网易大神前未确认阴阳师在前台，停止切换应用')
        launched = False
        try:
            self._launch()
            launched = True
            self._sign_and_claim()
        except (BigGodSignInError, RequestHumanTakeover):
            raise
        except Exception as exc:
            # 第三方界面和设备响应可能含个人信息，不能写入推送。
            stage = '识别网易大神界面' if launched else '打开网易大神'
            raise BigGodSignInError(f'{stage}失败（{type(exc).__name__}）') from exc
        finally:
            self._restore_game()
            if launched:
                self._close_app()
