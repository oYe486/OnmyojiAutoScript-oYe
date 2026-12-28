# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import json
import re
import requests
from datetime import datetime
from module.atom.image import RuleImage
from module.atom.click import RuleClick
from module.base.click_policy import SUBMIT
from module.base.ui_transition import StableObservation
from module.exception import TaskEnd
from module.logger import logger
from tasks.Component.GeneralBattle.assets import GeneralBattleAssets
from tasks.Component.RightActivity.right_activity import RightActivity
from tasks.FrogBoss.assets import FrogBossAssets
from tasks.FrogBoss.config import Strategy


class ScriptTask(RightActivity, FrogBossAssets, GeneralBattleAssets):
    """对弈竞猜 呱老板"""
    betted_status = None

    C_BET_REWARD_CLOSE = RuleClick(roi_front=(1075, 452, 1, 1), roi_back=(1075, 452, 1, 1),
                                  profile='High', name='FB_BET_REWARD_CLOSE')

    def _bet_view(self):
        for marker in (self.I_FROG_MALL, self.I_GOLD_30_CHECK):
            if self.appear(marker):
                return marker
        if self.ui_dialog_visible():
            return None
        for marker in (self.I_BETTED, self.I_FROG_BOSS_REST, self.I_BET_SUCCESS, self.I_BET_FAILURE):
            if self.appear(marker):
                return marker
        if not self.appear(self.I_BET_SURE) and self.appear(self.I_BET_LEFT) and self.appear(self.I_BET_RIGHT):
            return self.I_BET_LEFT
        return None

    def _close_overlay(self, overlay, timeout=10):
        button = self.I_FORG_MALL_CLOSE if overlay is self.I_FROG_MALL else self.C_BET_REWARD_CLOSE
        self.ui_transition(button, lambda: not self.appear(overlay), policy=SUBMIT, timeout=timeout,
                           guard=lambda: self._bet_view() is overlay)

    def run(self):
        self.enter(self.I_FROG_BOSS_ENTER, arrived=lambda: self._bet_view() is not None)
        while True:
            view = self.ui_wait_value(self._bet_view, stage='确认对弈页面')
            if view in (self.I_FROG_MALL, self.I_GOLD_30_CHECK):
                self._close_overlay(view)
                continue
            if view in (self.I_BETTED, self.I_FROG_BOSS_REST):
                break
            if view in (self.I_BET_SUCCESS, self.I_BET_FAILURE):
                self.detect()
                self._next_competition()
                continue
            if self.do_bet():
                break

        logger.info('FrogBoss end')
        if self.config.model.frog_boss.frog_boss_config.enable_push_notify:
            self.push_notify(content=f'已竞猜: {self.betted_status}')
        if not self.betted_status:
            self.push_notify(content=f'未成功竞猜')
        self.set_next_run(task='FrogBoss', success=True)
        raise TaskEnd('FrogBoss')

    def _next_competition(self):
        step = self.ui_step('对弈下一局', SUBMIT, timeout=20)
        while True:
            step.frame()
            view = self._bet_view()
            if view in (self.I_FROG_MALL, self.I_GOLD_30_CHECK):
                self._close_overlay(view, step.remaining())
            elif view in (self.I_BET_LEFT, self.I_BETTED, self.I_FROG_BOSS_REST):
                return
            elif self.appear(self.I_REWARD):
                self.ui_transition(self.I_REWARD, lambda: not self.appear(self.I_REWARD),
                                   policy=SUBMIT, timeout=step.remaining())
            elif self.appear(self.I_BET_SUCCESS_BOX):
                self.ui_transition(self.I_BET_SUCCESS_BOX, lambda: not self.appear(self.I_BET_SUCCESS_BOX),
                                   policy=SUBMIT, timeout=step.remaining())
            elif self.appear(self.I_NEXT_COMPETITION) and not self.ui_dialog_visible():
                step.submit(self.I_NEXT_COMPETITION)

    def do_bet(self):
        logger.hr('do bet', level=2)
        self.screenshot()
        if self._bet_view() is not self.I_BET_LEFT:
            return False
        count_left = self.O_LEFT_COUNT.ocr(self.device.image)
        count_right = self.O_RIGHT_COUNT.ocr(self.device.image)
        match self.config.model.frog_boss.frog_boss_config.strategy_frog:
            case Strategy.Majority:
                click_image = self.I_BET_LEFT if count_left > count_right else self.I_BET_RIGHT
            case Strategy.Minority:
                click_image = self.I_BET_LEFT if count_left < count_right else self.I_BET_RIGHT
            case Strategy.Dashen:
                click_image = self.get_dashen(count_left, count_right)
            case _:
                raise ValueError(f'Unknown bet mode: {self.config.model.frog_boss.frog_boss_config.strategy_frog}')
        logger.info(f'You strategy is {self.config.model.frog_boss.frog_boss_config.strategy_frog} and bet on {click_image}')
        self.ui_transition(click_image, [self.I_GOLD_30, self.I_GOLD_30_CHECK, self.I_FROG_MALL,
                                          self.I_BETTED, self.I_FROG_BOSS_REST],
                           policy=SUBMIT, guard=lambda: self._bet_view() is self.I_BET_LEFT)
        outcome = self.confirm_bet()
        if outcome is self.I_BETTED:
            self.betted_status = '左' if click_image == self.I_BET_LEFT else '右'
        return outcome is not None

    def confirm_bet(self):
        """金额、下注和确认各一次。商店和奖励说明可能遮挡仍能匹配的按钮。"""
        step = self.ui_step('选择竞猜金额', SUBMIT, timeout=20)
        selected = confirmed = False
        dialogs = [self.I_UI_SURE, self.I_UI_CONFIRM]
        finished = StableObservation()
        while True:
            now = step.frame()
            view = self._bet_view()
            if view in (self.I_FROG_MALL, self.I_GOLD_30_CHECK):
                finished.reset()
                self._close_overlay(view, step.remaining())
                continue
            if view in (self.I_BETTED, self.I_FROG_BOSS_REST, self.I_BET_LEFT):
                if view is self.I_BET_LEFT and selected:
                    continue
                if finished.matches(now, 0.25, view.name):
                    step.check()
                    step.finish()
                    return None if view is self.I_BET_LEFT else view
                continue
            finished.reset()
            if self.ui_dialog_visible():
                if selected and step.attempts and not confirmed:
                    self.ui_transition(dialogs, lambda: not self.appear(dialogs),
                                       policy=SUBMIT, block_dialog=False, timeout=step.remaining(),
                                       guard=lambda: not self.appear([self.I_FROG_MALL, self.I_GOLD_30_CHECK]))
                    confirmed = True
                continue
            if not self.appear(self.I_BET_SURE):
                continue
            if selected:
                step.submit(self.I_BET_SURE)
            elif self.appear(self.I_GOLD_30):
                # 金币袋下半部是奖励说明，沿用任务专用的上半部随机落点。
                x, y, w, h = self.I_GOLD_30.roi_front
                area = (x + w // 4, y + h // 8, w // 2, h // 3)
                region = RuleClick(roi_front=area, roi_back=area, profile='High', name='FB_GOLD_30_SELECT')
                if step.submit(region):
                    selected = True
                    step.finish()
                    step = self.ui_step('确认竞猜', SUBMIT, timeout=step.remaining())

    def detect(self) -> bool:
        """
        检测是左边赢了还是右边赢的
        :return: True 左边赢了
        """
        if self.appear(self.I_SUCCESS_LEFT) and self.appear(self.I_FAILURE_RIGHT):
            result = True
            logger.info('Left win')
        elif self.appear(self.I_SUCCESS_RIGHT) and self.appear(self.I_FAILURE_LEFT):
            result = False
            logger.info('Right win')
        else:
            result = True
        return result

    def get_dashen(self, count_left, count_right) -> RuleImage:
        """
        获取博主的策略选择，整合多个博主的投注策略，并返回最终的下注建议
        :return: 'left' 或 'right' 的下注目标
        """
        logger.info('Fetching strategy from multiple Dashen UPer')
        # 定义正则表达式
        red_regex = re.compile(r'(押红|押左|压红|压左|红方|红色|我红|我左|红优|左|红六|红七|红八|红九|红十|91开|82开|73开|64开)')
        blue_regex = re.compile(r'(押蓝|押右|压蓝|压右|蓝方|蓝色|我蓝|我右|蓝优|右|蓝六|蓝七|蓝八|蓝九|蓝十|19开|28开|37开|46开)')

        # 获取 feedId 的函数
        def get_feed_id(uid):
            url = f'https://inf.ds.163.com/v1/web/feed/basic/getSomeOneFeeds?feedTypes=1,2,3,4,6,7,10,11&someOneUid={uid}'
            response = requests.get(url)
            if response.status_code == 200:
                data = response.json()
                if 'result' in data and 'feeds' in data['result'] and len(data['result']['feeds']) > 0:
                    return data['result']['feeds'][0]['id']
            return None

        # 获取 feed 详细信息的函数
        def get_feed_details(feed_id):
            url = f'https://inf.ds.163.com/v1/web/feed/basic/facade?feedId={feed_id}'
            response = requests.get(url)
            if response.status_code == 200:
                data = response.json()
                try:
                    user_nick = data['result']['userInfos'][0]['user']['nick']
                    create_time = data['result']['feed']['createTime']
                    content_json = data['result']['feed']['content']
                    content_data = json.loads(content_json)
                    body_text = content_data['body']['text']
                    return {
                        'user_nick': user_nick,
                        'create_time': create_time,
                        'body_text': body_text
                    }
                except (KeyError, IndexError, json.JSONDecodeError):
                    return None
            return None

        # 检查发布时间是否符合规则
        def is_time_valid(create_time):
            # 定义时间段
            valid_time_ranges = [(10, 12), (12, 14), (14, 16), (16, 18), (18, 20), (20, 22), (22, 24)]
            now = datetime.now()
            # now = datetime(year=2024, month=10, day=3, hour=19, minute=45, second=0)  # 指定时间读取历史文章

            # 获取发布时间
            post_time = datetime.fromtimestamp(create_time / 1000)  # 假设 create_time 是毫秒级时间戳
            post_hour = post_time.hour

            # 检查发布时间是否在有效时间段内
            for start, end in valid_time_ranges:
                if start <= post_hour < end and start <= now.hour < end:
                    return True
            return False

        # 分析 body_text 来判断投注结果
        def analyze_bet(body_text):
            red_span=9999
            blue_span=9999
            if red_regex.search(body_text):
                red_span=red_regex.search(body_text).start()
            if blue_regex.search(body_text):
                blue_span=blue_regex.search(body_text).start()
            if red_span < blue_span:
                return 'LEFT'
            elif red_span > blue_span:
                return 'RIGHT'
            return 'Unknown'

        # 提供的 uid 列表
        uids = [
            {"name": "面灵气喵", "id": "462382f1127b46c5add1185d88f0ea40"},
            {"name": "余岁岁", "id": "54399446d5084a0e8878dac8f6ff56d0"},
            {"name": "七面相", "id": "840742d60e4a43208605ae68ca8c3f64"},
            {"name": "待机中的徐ok", "id": "c3c989fae4074d04b478b8ba47ae4120"},
            {"name": "雯雯", "id": "aaa923436aa440df9ac1ee3f47387b99"},
            {"name": "晨时微凉", "id": "72584a679e2f45b6859566b5523400d5"},
            {"name": "梅布斯尼", "id": "3d4726d99f2642a485729695b798cb8c"},
            {"name": "鸽海成路", "id": "1d2dcbbd7e3d481c8d0f27ba4ff0dc71"},
            {"name": "徐清林", "id": "21657a558bdd4ddfb6501298350336e7"},
            {"name": "不包邮哦亲", "id": "0e4e0c5a1e494a1fa9a58ac55de689c1"},
            {"name": "天真珈百璃", "id": "30e383c884f844a18a7a76fe3c1e888f"},
            {"name": "薛定谔家查查尔", "id": "d9dc2a75497c4a91b2db1e909a36544d"},
            {"name": "嘤嘤井", "id": "e7107cd3010e418da26672669d8eeb5e"},
            {"name": "Prince班崎", "id": "74adeb1bfb2b4cf382edbbb430da2149"},
            {"name": "靠脸混饭", "id": "e87f855f36f24b34b9d8f8a4fb2d62b2"},
            {"name": "夜神月丶L", "id": "82de68c7672e4b6da65493fb829b57b6"},
            {"name": "是大荣啦", "id": "f6d6bb15d6024200a985752e2ab4c373"},
            {"name": "炒饭菌", "id": "06e2bba14a914012bc8064601cfa19ea"},
            {"name": "清流不加班", "id": "8982241de1844638b4bb455139b8dcc0"},
            {"name": "槐夏三十", "id": "a9724e98c1cb4a4e931ebc3f467ea73d"},
            {"name": "落沫颜", "id": "e9b0a16325af46628e8dfb9e7942cf1d"},
            {"name": "Mico林木森", "id": "b6b5bc8277e34f69aeca018db0081397"},
            {"name": "查查尔", "id": "d9dc2a75497c4a91b2db1e909a36544d"},
            {"name": "CC南浔", "id": "74db771d92a54c28ae3e98d19aa565a3"},
            {"name": "冰七喜Den", "id": "e498e524252041e29999b38e57c4df1d"},
            {"name": "行水姑娘", "id": "30b0c2923faa483f95572c324a5bc910"},
            {"name": "更慕林", "id": "e32aedbdd8da46a5b5b497a16c4b7658"}
            # ... 可以添加更多 uid
        ]


        # 主函数，遍历这批 uid
        count_uper_left = 0  # 统计博主投注左侧红方次数
        count_uper_right = 0  # 统计博主投注右侧蓝方次数

        for user in uids:
            uid = user['id']
            name = user['name']
            feed_id = get_feed_id(uid)
            if feed_id:
                details = get_feed_details(feed_id)
                # 检查 create_time 和 body_text
                if details and is_time_valid(int(details['create_time'])) and details['body_text']:
                    bet_result = analyze_bet(details['body_text'])
                    bet_rate = (re.compile(r"([5-9]\d%|\d+开|[一二三四五六七八九十零]+开|([红蓝][一二三四五六七八九十零,0-9])+)")
                            .search(details.get('body_text')))
                    if bet_rate:
                        bet_rate = ',' + bet_rate.group()
                    else:
                        bet_rate = ''
                    # 输出博主结论，可省略
                    # logger.info(f"{name}({details['user_nick']}) has bet on the {bet_result}{bet_rate}")

                    # 根据投注结果更新统计
                    if bet_result == 'LEFT':
                        count_uper_left += 1
                    elif bet_result == 'RIGHT':
                        count_uper_right += 1

        # 最终输出决策
        if count_uper_left > count_uper_right:
            logger.info(f"Final decision: The best bet is LEFT({count_uper_left}:{count_uper_right})")
            return self.I_BET_LEFT  # 返回下注的目标是左边
        elif count_uper_right > count_uper_left:
            logger.info(f"Final decision: The best bet is RIGHT({count_uper_right}:{count_uper_left})")
            return self.I_BET_RIGHT  # 返回下注的目标是右边
        else:
            logger.info("Final decision:Left and right bets are equal, default bet is minority")
            # 若五五开则投注少数博反压奖励
            if count_left < count_right:
                return self.I_BET_LEFT
            else:
                return self.I_BET_RIGHT


if __name__ == '__main__':
    from module.config.config import Config
    c = Config('16448')
    t = ScriptTask(c)

    t.run()

