# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import re
from module.atom.image import RuleImage
from module.logger import logger
from tasks.Component.Buy.buy import Buy
from tasks.RichMan.config import SpecialRoom
from tasks.RichMan.mall.navbar import MallNavbar


class Special(Buy, MallNavbar):

    def execute_special(self, con: SpecialRoom = None):
        logger.hr('特殊商店', 2)
        if not con:
            con = self.config.rich_man.special_room
        if not con.enable:
            logger.info('Special room is not enable')
            return

        self._enter_special()
        pending = [
            (self.I_SP_BUY_TOTEM, self._special_totom, con.totem_pass),
            (self.I_SP_BUY_MEDIUM, self._special_medium, con.medium_bondling_discs),
            (self.I_SP_BUY_LOW, self._special_low, con.low_bondling_discs),
        ]
        while True:
            target = self.ui_scroll_find(
                self.S_SP_DOWN, [item[0] for item in pending] + [self.I_SP_SWIPE_CHECK_JADE],
                guard=lambda: self.appear(self.I_SIDE_CHECK_SPECIAL))
            if target is self.I_SP_SWIPE_CHECK_JADE:
                self.save_image()
                return
            item = next(item for item in pending if item[0] is target)
            pending.remove(item)
            _, buy, amount = item
            buy(amount)

    def _special_totom(self, totem_pass: bool):
        """
        购买御灵，要求必须下滑出现御灵
        :return:
        """
        logger.hr('购买御灵券', 3)
        if not totem_pass:
            logger.info('Buy totem is disabled')
            return
        # 检查剩余数量
        buy_number = 40
        remain_number = self._special_check_remain(self.I_SP_BUY_TOTEM)
        if remain_number < buy_number:
            logger.warning(f'Totem is not enough: {remain_number}')
            if remain_number <= 0:
                logger.warning('Totem remain is empty')
                return
            buy_number = remain_number
        # 用金币买的没必要再检查金币
        # 购买
        self.buy_more(self.I_SP_BUY_TOTEM)

    def _special_medium(self, buy_number: int = 10):
        """
        购买中级盘，要求必须下滑出现中级盘
        :return:
        """
        logger.hr('Buy medium', 3)
        if buy_number <= 0:
            logger.info('Buy medium is disabled')
            return
        # 检查剩余数量
        remain_number = self._special_check_remain(self.I_SP_BUY_MEDIUM)
        if remain_number < buy_number:
            logger.warning(f'Medium is not enough: {remain_number}')
            if remain_number <= 0:
                logger.warning('Medium remain is empty')
                return
            buy_number = remain_number
        # 用金币买的没必要再检查金币
        # 购买 , 中级盘一次最多购买20个
        buy_max = 20
        logger.info(f'Buy number is {buy_number}')
        if buy_number >= buy_max:
            buy_cycles_number = buy_number // buy_max
            buy_res_number = buy_number % buy_max
        else:
            buy_cycles_number = None
            buy_res_number = buy_number

        if buy_cycles_number:
            for i in range(buy_cycles_number):
                if not self.buy_more(self.I_SP_BUY_MEDIUM):
                    return False
        if buy_res_number:
            self.buy_more(self.I_SP_BUY_MEDIUM, buy_res_number)

    def _special_low(self, buy_number: int = 10):
        """
        购买低级盘，要求必须下滑出现低级盘
        :return:
        """
        logger.hr('Buy low', 3)
        if buy_number <= 0:
            logger.info('Buy low is disabled')
            return
        # 检查剩余数量
        remain_number = self._special_check_remain(self.I_SP_BUY_LOW)
        if remain_number < buy_number:
            logger.warning(f'Low is not enough: {remain_number}')
            if remain_number <= 0:
                logger.warning('Low remain is empty')
                return
            buy_number = remain_number
        # 用金币买的没必要再检查金币
        # 购买 , 低级级盘一次最多购买20个
        buy_max = 20
        logger.info(f'Buy number is {buy_number}')
        if buy_number >= buy_max:
            buy_cycles_number = buy_number // buy_max
            buy_res_number = buy_number % buy_max
        else:
            buy_cycles_number = None
            buy_res_number = buy_number
        if buy_cycles_number:
            for i in range(buy_cycles_number):
                if not self.buy_more(self.I_SP_BUY_LOW):
                    return False
        if buy_res_number:
            self.buy_more(self.I_SP_BUY_LOW, buy_res_number)

    def _special_check_remain(self, target: RuleImage):
        """
        检查这个种类的剩余， 要求必须这个出现在当前的页面
        :param target:
        :return:
        """
        result = target.match(self.device.image)
        if not result:
            self.save_image(wait_time=0, image_type=True, push_flag=True, content=f"未识别到 {target}")
            return 0
        upper_midpoint = target.roi_front[0] + target.roi_front[2] // 2, target.roi_front[1]
        # 重设roi
        roi = self.O_SP_RES_NUMBER.roi
        self.O_SP_RES_NUMBER.roi[0] = upper_midpoint[0] - roi[2] // 2
        self.O_SP_RES_NUMBER.roi[1] = upper_midpoint[1] - roi[3]

        result = self.O_SP_RES_NUMBER.ocr(self.device.image)
        result = result.replace('？', '2').replace('?', '2').replace(';', '：').replace('火', '次').replace('教', '数')
        result = result.replace('刺', '剩').replace('利', '剩')
        try:
            if result == '售馨':
                result = 0
            elif '：' in result or ':' in result:
                result = re.findall(r'剩余购买次数[:：](\d+)', result)[0]
                result = int(result)
            else:
                result = re.findall(r'本周剩余数量(\d+)', result)[0]
                result = int(result)
        except:
            result = 0
            logger.info(f'图片的ROI是: {target.roi_front}')
            logger.info(f'上中点是：{upper_midpoint}')
            logger.info(f'数字的ROI是: {self.O_SP_RES_NUMBER.roi}')
            self.save_image(wait_time=0, image_type=True,push_flag=True,content=f"{target}剩余数量为0")
        logger.info(f'Remain number is [{result}]')
        return result


if __name__ == '__main__':
    from module.config.config import Config

    c = Config('4399-1')
    t = Special(c)
    t.screenshot()

    t.execute_special()
