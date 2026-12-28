from datetime import datetime, timedelta

from module.base.timer import Timer
from module.exception import TaskEnd
from module.logger import logger
from tasks.ActivityCommon.challenge import Challenge
from tasks.Component.GeneralBattle.config_general_battle import GreenMarkType
from tasks.Component.GreenMark.green_mark import GreenMark


class ScriptTask(GreenMark, Challenge):
    ocr_target = False

    def run(self) -> None:
        timer = Timer(10).start()
        logger.warning("请在挑战界面开始简单爬塔")
        while not self.get_best_fire():
            if timer.reached():
                logger.warning("未找到挑战按钮")
                self.set_next_run(success=False)
                raise TaskEnd

        self.start_battle(self.config.activity_simple)

        self.push_notify(f"✅ 简单爬塔 挑战完成")
        self.set_next_run()
        raise TaskEnd


    def start_battle(self, conf):
        config = conf.simple_config
        limit_time = config.limit_time
        # 限制次数
        self.limit_count = config.limit_count
        # 限制时间
        self.limit_time: timedelta = timedelta(hours=limit_time.hour, minutes=limit_time.minute,
                                               seconds=limit_time.second)

        while True:
            if self.limit_time + self.start_time < datetime.now():
                logger.info("时间已到")
                break
            if self.current_count >= self.limit_count:
                logger.info("次数已到")
                break
            entered = self.enter_battle()
            if not entered:
                break
            if self.run_general_battle(config=conf.general_battle):
                logger.info("通用战斗成功")

    def green_mark(self, enable: bool = False, mark_mode: GreenMarkType = GreenMarkType.GREEN_MAIN):
        """
        :param enable: 是否启用
        :param mark_mode: 模式
        :return:
        """
        if enable:
            if not self.green_mark_ocr(mark_mode, self.ocr_target):
                logger.info("未识别到式神（青）")
                self.ocr_target = True
                self.green_mark_ocr(mark_mode, self.ocr_target)

    def get_best_fire(self):
        if not hasattr(self, '_challenge_templates'):
            self._challenge_templates = self._load_image_template(
                self.challenge_folder, roi_front=(1100, 540, 170, 170), roi_back=(819, 471, 457, 244))
        self.screenshot()
        if self.ui_dialog_visible() or self.appear(self.I_UI_REWARD):
            return False
        best = self._best_challenge(self._challenge_templates)
        if best is None:
            return False
        self.fire = best
        logger.info(f'简单爬塔挑战按钮 {best}，置信度 {best.max_val}')
        return True


if __name__ == '__main__':
    from module.config.config import Config

    c = Config('wy')
    t = ScriptTask(c)
    # t.screenshot()

    t.run()
