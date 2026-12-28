# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from copy import copy
from time import monotonic

from module.atom.image import RuleImage
from module.atom.ocr import RuleOcr
from module.base.ui_transition import TransitionTimeout
from module.exception import GameStuckError
from module.logger import logger
from tasks.Component.GeneralBuff.assets import GeneralBuffAssets
from tasks.base_task import BaseTask


class GeneralBuff(BaseTask, GeneralBuffAssets):

    def open_buff(self):
        """
        打开buff的总界面
        :return:
        """
        logger.info('打开 buff')
        self.ui_transition(self.I_BUFF_1, self.I_CLOUD, stage='打开加成面板')
        deadline = monotonic() + 15
        while True:
            self.screenshot()
            if monotonic() >= deadline:
                raise GameStuckError('加成列表回顶超时')
            if self.ui_dialog_visible() or not self.appear(self.I_CLOUD):
                continue
            if self.appear(self.I_AWAKE):
                return
            self.swipe(self.S_BUFF_UP, interval=2)

    def close_buff(self):
        self.ui_transition(self.I_BUFF_1, lambda: not self.appear(self.I_CLOUD), stage='关闭加成面板')

    def click_buff(self, is_open: bool = True):
        source, selected = (self.I_CLOSE_RED, self.I_OPEN_YELLOW) if is_open else (
            self.I_OPEN_YELLOW, self.I_CLOSE_RED)
        try:
            return self.ui_select(source, selected, guard=lambda: self.appear(self.I_CLOUD),
                                  stage='切换加成', timeout=5)
        except TransitionTimeout:
            # 无此加成时保留原来的可选行为，防止连点同一行。
            logger.warning('未确认加成开关，跳过本项')
            return False

    click_buff_image = click_buff

    def get_area(self, buff: RuleOcr):
        """
        获取要点击的开关buff的区域
        :param buff:
        :return:  如果没有就返回None
        """
        # 防止邀请框挡住BUFF框架
        self.reject_invite()
        self.screenshot()
        area = self.ocr_result(buff)
        if area == tuple([0, 0, 0, 0]):
            logger.warning(f'No {buff.name} buff')
            return None

        # 开始的x坐标就是文字的右边
        start_x = area[0] + area[2] + 10  # 10是文字和开关之间的间隔
        start_y = area[1] - 10
        width = 80  # 开关的宽度 80够了
        height = area[3] + 20
        return int(start_x), int(start_y), int(width), int(height)

    def set_switch_area(self, area):
        """
        设置开关的区域
        :param area:
        :return:
        """
        for name in ('I_OPEN_YELLOW', 'I_CLOSE_RED'):
            button = copy(getattr(self, name))
            button.roi_front = list(button.roi_front)
            button.roi_back = tuple(area)
            setattr(self, name, button)

    def gold_50(self, is_open: bool = True):
        """
        金币50buff
        :param is_open: 是否打开
        :return:
        """
        logger.info('Gold 50 buff')
        area = self.get_area(self.O_GOLD_50)
        if not area:
            logger.warning('No gold 50 buff')
            return
        self.set_switch_area(area)
        self.click_buff(is_open)

    def gold_100(self, is_open: bool = True):
        """
        金币100buff
        :param is_open: 是否打开
        :return:
        """
        logger.info('Gold 100 buff')
        area = self.get_area(self.O_GOLD_100)
        if not area:
            logger.warning('No gold 100 buff')
            return
        self.set_switch_area(area)
        self.click_buff(is_open)

    def _exp_switch(self, rule, is_open):
        deadline = monotonic() + 15
        moved = None
        while monotonic() < deadline:
            area = self.get_area(rule)
            now = monotonic()
            if now >= deadline:
                break
            if not area or self.ui_dialog_visible() or not self.appear(self.I_CLOUD):
                continue
            if moved is not None and now - moved < 0.5:
                continue
            self.set_switch_area(area)
            if self.appear([self.I_OPEN_YELLOW, self.I_CLOSE_RED]):
                return self.click_buff(is_open)
            if moved is None or now - moved >= 2:
                self.device.swipe(p2=(530, 240), p1=(580, 320))
                moved = monotonic()
        logger.warning(f'未定位经验加成 {rule.name}')
        return False

    def exp_50(self, is_open: bool = True):
        return self._exp_switch(self.O_EXP_50, is_open)

    def exp_100(self, is_open: bool = True):
        return self._exp_switch(self.O_EXP_100, is_open)

    def get_area_image(self, target: RuleImage) -> list:
        """
        获取觉醒加成或者是御魂加成所要点击的区域
        因为实在的图片比ocr快
        :param target:
        :return:
        """
        logger.info(f'Get {target.name} buff area')
        for attempt in range(2):
            self.reject_invite()
            self.screenshot()
            if target.match(self.device.image):
                break
            if attempt == 0:
                self.save_image(content=f'No {target.name} buff', push_flag=True, image_type=True, wait_time=0)
                self.open_buff()
        else:
            return None
        start_x = int(target.front_center()[0] + 364)
        start_y = int(target.roi_front[1])
        width = 80
        height = int(target.roi_front[3])
        return [start_x, start_y, width, height]

    def awake(self, is_open: bool = True):
        """
        觉醒buff
        :param is_open: 是否打开
        :return:
        """
        logger.info('Awake buff')
        self.screenshot()
        area = self.get_area_image(self.I_AWAKE)
        if not area:
            logger.warning('No awake buff')
            return
        self.set_switch_area(area)
        self.click_buff_image(is_open)

    def soul(self, is_open: bool = True):
        """
        御魂buff
        :param is_open: 是否打开
        :return:
        """
        logger.info('Soul buff')
        self.screenshot()
        area = self.get_area_image(self.I_SOUL)
        if not area:
            logger.warning('No soul buff')
            return
        self.set_switch_area(area)
        self.click_buff_image(is_open)

    def reject_invite(self):
        from tasks.Component.GeneralInvite.assets import GeneralInviteAssets as gia
        while 1:
            self.screenshot()
            if not (self.appear(gia.I_I_REJECT_1) or self.appear(gia.I_I_REJECT_2) or self.appear(gia.I_I_REJECT_3)):
                break
            if self.appear(gia.I_I_REJECT_3):
                self.click(gia.I_I_REJECT_3, 6)
                continue
            if self.appear(gia.I_I_REJECT_2):
                self.click(gia.I_I_REJECT_2, 6)
                continue
            if self.appear(gia.I_I_REJECT_1):
                self.click(gia.I_I_REJECT_1, 6)
                continue


if __name__ == '__main__':
    from module.config.config import Config

    c = Config('百鬼')
    t = GeneralBuff(c)

    t.open_buff()
    # t.screenshot()
    #
    # t.awake(is_open=True)
    # t.soul(is_open=True)
    # t.gold_50(is_open=True)
    # t.gold_100(is_open=True)
    # t.exp_50(is_open=True)
    # t.exp_100(is_open=True)

    # t.awake(is_open=False)
    # t.soul(is_open=False)
    t.gold_50(is_open=False)
    t.gold_100(is_open=False)
    t.exp_50(is_open=False)
    t.exp_100(is_open=False)
    t.close_buff()

