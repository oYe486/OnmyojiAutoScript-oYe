"""公共导航和切号复用启动登录流程，保留棋局恢复和异常重启。"""
from module.exception import RequestHumanTakeover, GameTooManyClickError, GameStuckError
from module.logger import logger
from tasks.Chess.assets import ChessAssets
from tasks.Component.GeneralBattle.assets import GeneralBattleAssets
from tasks.Restart.login import LoginHandler


class LoginService(LoginHandler):
    def _login_recovered(self):
        return self.appear(self.I_CHECK_CHESS) and not self.appear(self.I_BACK_RED, threshold=0.9)

    def _login_popup(self):
        for button in (self.I_CHESS_RANK_GOTO_LOBBY, self.I_CHESS_EXIT_TO_LOBBY, self.I_CHESS_EXIT_TO_LOBBY_2):
            if self.appear(button):
                # 奖励可能遮住标题，但底层按钮仍能命中。先关奖励，下一帧再判断。
                target = GeneralBattleAssets.C_REWARD_LEFT if self.appear(ChessAssets.I_REWARD_POPUP) else button
                self.click(target, interval=1.5)
                return True
        if self.appear(self.I_CHECK_CHESS_RANK):
            self.click(GeneralBattleAssets.C_REWARD_LEFT, interval=1.5)
            return True
        return any(self.appear_then_click(rule, interval=interval) for rule, interval in (
            (self.I_LOGIN_LOAD_DOWN, 1),
            (self.I_LOGIN_RED_CLOSE, 0.6),
            (self.I_LOGIN_YELLOW_CLOSE, 0.6),
            (self.I_LOGIN_LOGIN_ONMYOJI_GENIE, 1),
        ))

    def app_handle_login(self) -> bool:
        try:
            return super().app_handle_login()
        except (GameTooManyClickError, GameStuckError) as e:
            logger.warning(e)
            self.device.app_stop()
            self.device.app_start()

        logger.critical('Login failed')
        logger.critical('Onmyoji server may be under maintenance, or you may lost network connection')
        raise RequestHumanTakeover
