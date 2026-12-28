"""Post-task friend assistance, with an explicit scheduler handoff."""
import time

from module.exception import GameStuckError, TaskEnd
from module.logger import logger


class MetaDemonResident:
    def _resident_checkpoint(self):
        """Only the main scheduler selects work; residency never precedes ready work."""
        self.config.reload()
        self.conf = self.config.meta_demon
        if not (self.conf.scheduler.enable and self.conf.meta_demon_config.resident_enable):
            self.config.__dict__['meta_demon_residency_requested'] = False
            self._resident_yield()
        self.config.update_scheduler()
        # pending_task also includes executable idle goals. normal_pending_task
        # alone would let observation starve those goals indefinitely.
        if self.config.normal_pending_task or self.config.pending_task:
            self._resident_yield()

    def run_resident(self):
        original_close = self.ui_close
        self._resident_mode = True
        try:
            self.before_run()
            self._resident_loop()
        finally:
            self._restore_navigation()
            self.ui_close = original_close

    def _resident_loop(self):
        guard = getattr(self.device, 'activity_guard', None)
        if guard is not None:
            guard.finish()
        activity = self.config.__dict__.get('meta_demon_resident_activity', lambda active: None)
        activity(False)
        while True:
            self._resident_checkpoint()
            if guard is not None:
                guard.checkpoint()
                # A rest may have reloaded/disabled the task; read again before
                # navigation or clicking a friend card.
                self._resident_checkpoint()
            self.screenshot()
            if not self._boss_page_visible():
                # The user controls whether observation is active by entering or
                # leaving the event page. Never navigate back on their behalf.
                self._resident_wait('超鬼王驻守：当前不在挑战页，暂停助战监听')
                continue
            fatigue, total = self._read_fatigue()
            can_assist = self.conf.meta_demon_config.auto_tea or fatigue < total
            accepted = False
            if can_assist:
                settling = self.appear(self.I_MD_SETTLING)
                if (self._friend_active and self.appear(self.I_MD_FIRE) and not settling):
                    accepted = True  # Continue the same live encounter/count.
                else:
                    exclude = settling and self._selected_friend_frame(self.device.image) is not None
                    accepted = self._try_friend_boss(exclude_selected=exclude, skip_settling=True)
                self._friend_settlement_pending = False
            if accepted:
                self._resident_checkpoint()
                if not self._friend_active:
                    continue
                activity(True)
                if guard is not None:
                    guard.start()
                try:
                    self._refresh_current_boss_type(clear_on_failure=True)
                    if (self.cur_boss_type is None or not self.appear(self.I_MD_FIRE)
                            or self.appear(self.I_MD_SETTLING)
                            or (self._friend_active and
                                (not self.cur_boss_name or not self.appear(self.I_MD_FRIEND_OWNER)))):
                        raise GameStuckError('超鬼王驻留鬼王身份未确认，禁止挑战')
                    fatigue, total = self._read_fatigue()
                    if not self.conf.meta_demon_config.auto_tea and fatigue >= total:
                        continue
                    self._resident_checkpoint()
                    if self._select_attack() and self._prepare_lineup():
                        self._resident_checkpoint()
                        if not self.check_and_switch_powerful():
                            continue
                        self._resident_checkpoint()
                        if not self._friend_active:
                            continue
                        self.start_battle()
                        continue
                    # Respect the configured per-boss attack cap. Keep the live
                    # encounter and wait for it to disappear instead of resetting
                    # its count by reselecting the same card.
                finally:
                    if guard is not None:
                        guard.finish()
                    activity(False)
            # Re-read due tasks after scanning/attempting assistance, without
            # selecting or consuming a manual/cooperation request ourselves.
            self._resident_wait('超鬼王驻守：等待符合条件的好友鬼王')

    def _resident_wait(self, message):
        self._resident_checkpoint()
        logger.info(message)
        # Only observation is an intentional idle wait. Interactions and battles
        # retain their own deadlines and device stuck detection.
        self.device.stuck_record_clear()
        self.device.click_record_clear()
        time.sleep(5)

    def _resident_yield(self):
        self._restore_navigation()
        raise TaskEnd
