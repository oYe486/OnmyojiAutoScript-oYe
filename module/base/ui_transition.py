"""单个界面操作的观察期、输入及确认。每个实例只服务一次调用。"""
import random
from time import monotonic

from module.base.click_policy import ClickPolicy, keep_original_clicks, prepared_click, trace_enabled
from module.base.protect import click_timing_enabled
from module.exception import GameStuckError
from module.logger import logger


class TransitionTimeout(GameStuckError):
    pass


class StableObservation:
    """只比较目标身份和局部位置，不受聊天、动画背景等无关区域影响。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.since = None

    def matches(self, now, seconds, key, position=()):
        if (self.since is None or key != self.key or len(position) != len(self.position)
                or any(abs(a - b) > 4 for a, b in zip(position, self.position))):
            self.key = key
            self.position = tuple(position)
            self.since = now
            return False
        return now - self.since >= seconds


class UITransition:
    """调用者每帧先判断结果，只有仍可安全操作时才调用 submit。

    没有调用 submit 的帧会中断连续稳定计时。补点必须重新证明是同一操作。
    """

    def __init__(self, task, stage: str, policy: ClickPolicy, deadline, *, clock=monotonic):
        self.task, self.stage, self.policy = task, stage, policy
        self.clock, self.deadline = clock, deadline
        self.started = clock()
        self.attempts = 0
        self.last_click = None
        self.source = StableObservation()
        self.observed = False
        self.paced = (not keep_original_clicks(task) and not getattr(task, 'uses_task_click_timing', False)
                      and click_timing_enabled(task.config))
        self.reaction = random.uniform(*policy.reaction) if self.paced else 0
        self.frames = 0
        self.capture = self.processing = self.driver = self.observation = 0.0
        self.processing_since = None

    def end_processing(self):
        """识别与判断从截图返回计至输入前，不包含滑动或后续等待。"""
        if self.processing_since is not None:
            self.processing += self.clock() - self.processing_since
            self.processing_since = None

    def check(self):
        now = self.clock()
        if now >= self.deadline:
            self.finish('超时')
            raise TransitionTimeout(f'{self.stage}超时')
        return now

    def remaining(self):
        """子操作只使用本步骤剩余的时间。"""
        return self.deadline - self.check()

    def frame(self):
        self.end_processing()
        if not self.observed:
            self.source.reset()
        self.observed = False
        self.frame_start = self.check()
        self.task.screenshot()
        self.frames += 1
        self.sample = self.clock()
        self.processing_since = self.sample
        self.capture += self.sample - self.frame_start
        return self.check()

    def submit(self, target, *, action=None, key=None, position=None):
        """从本次截图重新定位。action 必须报告是否已提交，默认 click 无间隔时无返回契约。"""
        if self.observed or self.attempts >= self.policy.attempts:
            return False
        key = target.name if key is None else key
        if self.attempts and self.submitted_key != key:
            return False
        self.observed = True
        if position is None:
            position = target.roi_front
        stable = self.policy.retry if self.attempts else self.policy.stable
        if not self.source.matches(self.sample, stable, key, position):
            if self.source.since == self.sample:
                self.first_frame = self.frame_start
            return False
        # 截图、识别和稳定观察均计入反应时间。等待期间继续看新帧，不在旧坐标上休眠。
        now = self.check()
        if now - self.first_frame < self.reaction:
            return False

        def send():
            if action is not None:
                return action()
            self.task.click(target)
            return True

        self.end_processing()
        if self.paced:
            with prepared_click(self.task.device, target.name) as click:
                sent = send()
                self.driver += click.backend
        else:
            sent = send()
            self.driver += self.clock() - now
        if not sent:
            return False
        self.observation += now - self.source.since
        self.attempts += 1
        self.submitted_key = key
        self.last_click = self.clock()
        self.source.reset()
        return True

    def finish(self, outcome='已确认'):
        self.end_processing()
        if trace_enabled():
            now = self.clock()
            response = now - self.last_click if self.last_click is not None else 0
            logger.info(f'[点击耗时] {self.policy.kind}/{self.stage} {outcome} 次数={self.attempts} '
                        f'截图={self.frames}帧/{self.capture:.3f}s 识别判断={self.processing:.3f}s '
                        f'稳定观察={self.observation:.3f}s '
                        f'反应目标={self.reaction:.3f}s 后端={self.driver:.3f}s '
                        f'末次响应={response:.3f}s 总计={now - self.started:.3f}s')
