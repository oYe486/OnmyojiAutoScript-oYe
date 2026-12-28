"""未迁移任务沿用 b54e74b8 的换魂输入顺序、等待和选中规则。只用于隔离期间。"""
from time import sleep

from module.logger import logger


def click_preset(self) -> None:
    """
    点击预设
    :return:
    """
    while 1:
        self.screenshot()
        if self.appear(self.I_SOU_SWITCH_1):
            break
        if self.appear(self.I_SOU_SWITCH_2):
            break
        if self.appear(self.I_SOU_SWITCH_3):
            break
        if self.appear(self.I_SOU_SWITCH_4):
            break
        if self.appear(self.I_SOU_TEAM_PRESENT):
            break
        if self.appear_then_click(self.I_CANCEL):
            continue
        if self.appear_then_click(self.I_SOUL_PRESET, interval=3):
            continue
    logger.info('在切换御魂中点击预设')


def switch_soul_one(self, group: int, team: int) -> None:
    """
    设置一个队伍的预设御魂
    :param group: 只能是[1-8]
    :param team: 只能是[1-4]
    :return:
    """

    cur_text = ""
    while 1:
        self.screenshot()
        compare1 = self.O_SS_GROUP_NAME.detect_and_ocr(self.device.image)
        ocr_text = str([result.ocr_text for result in compare1])
        if cur_text == ocr_text:
            break
        cur_text = ocr_text
        self.swipe(self.S_SS_GROUP_SWIPE_UP, 1)
        sleep(0.5)

    if group < 1 or group > 8:
        raise ValueError('御魂分组配置错误，只支持 [1-8]')
    if team < 1 or team > 4:
        raise ValueError('御魂队伍配置错误，只支持 [1-4]')
    target_click = getattr(self, f'C_SOU_GROUP_{group}')
    for i in range(3):
        self.click(target_click)
        sleep(0.5)
    target_team = getattr(self, f'I_SOU_SWITCH_{team}')
    for i in range(3):
        sleep(0.8)
        self.screenshot()
        if self.appear(self.I_UI_SURE):
            while 1:
                self.click(self.I_UI_SURE, 3)
                self.screenshot()
                if self.appear_then_click(self.I_CHECK_BLOCK, interval=3):
                    continue
                if not self.appear(self.I_UI_SURE):
                    break
            continue
        self.appear_then_click(target_team, interval=3)

    logger.info(f'已切换御魂 [{group},{team}]')


def exit_shikigami_records(self) -> None:
    """
    退出式神录的界面
    :return:
    """
    while 1:
        self.screenshot()
        if not self.appear(self.I_SOU_CHECK_IN):
            break
        if self.appear_then_click(self.I_RECORD_SOUL_BACK, interval=1):
            continue
    logger.info('退出式神录')


def switch_soul_by_name(self, groupName, teamName):
    """
    保证在式神录的界面
    :return:
    """
    logger.hr('按名称切换御魂')
    last_group_text = ''
    while 1:
        self.screenshot()
        compare1 = self.O_SS_GROUP_NAME.detect_and_ocr(self.device.image)
        now_group_text = str([result.ocr_text for result in compare1])
        if now_group_text == last_group_text:
            break
        self.swipe(self.S_SS_GROUP_SWIPE_UP, 2)
        sleep(2.5)
        last_group_text = now_group_text
    logger.info('滑动到顶部 of group')

    while 1:
        self.screenshot()
        results = self.O_SS_GROUP_NAME.detect_and_ocr(self.device.image)
        text1 = [result.ocr_text for result in results]
        result = set(text1).intersection({groupName})
        if result and len(result) > 0:
            break
        self.swipe(self.S_SS_GROUP_SWIPE_DOWN)
        sleep(1.5)
    logger.info('向下滑动查找目标组')

    while 1:
        self.screenshot()
        self.O_SS_GROUP_NAME.keyword = groupName
        if self.ocr_appear_click(self.O_SS_GROUP_NAME):
            break
    logger.info(f'Select group {groupName}')

    last_team_text = ''
    while 1:
        self.screenshot()
        compare1 = self.O_SS_TEAM_NAME.detect_and_ocr(self.device.image)
        now_team_text = str([result.ocr_text for result in compare1])
        if now_team_text == last_team_text:
            break
        self.swipe(self.S_SS_TEAM_SWIPE_DOWN, 1.5)
        sleep(2)
        last_team_text = now_team_text
    logger.info('滑动到顶部 of team')

    while 1:
        self.screenshot()
        results = self.O_SS_TEAM_NAME.detect_and_ocr(self.device.image)
        text1 = [result.ocr_text for result in results]
        result = set(text1).intersection({teamName})
        if result and len(result) > 0:
            break
        self.swipe(self.S_SS_TEAM_SWIPE_UP, 0.3)
    logger.info('向上滑动查找目标队')

    while 1:
        self.screenshot()
        self.O_SS_TEAM_NAME.keyword = teamName
        if self.ocr_appear_click(self.O_SS_TEAM_NAME):
            break
    logger.info(f'Select team {teamName}')
    cnt_click: int = 0
    self.O_SS_TEAM_NAME.keyword = teamName
    while 1:
        self.screenshot()
        if cnt_click >= 4:
            break
        if self.appear_then_click(self.I_UI_SURE, interval=0.8):
            continue
        if self.ocr_appear(self.O_SS_TEAM_NAME, interval=1.5):
            x, _ = self.I_SOU_CLICK_PRESENT.coord()
            self.device.click(x=x, y=self.O_SS_TEAM_NAME.area[1], control_name=self.O_SS_TEAM_NAME.name)
            cnt_click += 1
            continue
    logger.info(f'Switch soul_one group {groupName} team {teamName}')
