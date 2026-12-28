# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey

from module.exception import GameStuckError
from module.logger import logger
from tasks.Restart.login import LoginHandler


class ScriptTask(LoginHandler):

    def run(self) -> None:
        """仅由异常恢复入口调用，登录成功后交回主调度器。"""
        logger.hr('异常重启游戏')
        self.device.app_stop()
        self.device.app_start()
        if not self.app_handle_login():
            raise GameStuckError('异常重启后未能确认登录成功')
