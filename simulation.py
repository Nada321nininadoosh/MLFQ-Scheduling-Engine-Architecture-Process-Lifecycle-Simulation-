import argparse
import json
import random
from dataclasses import dataclass

@dataclass
class Process:
    pid: str
    arrival: int
    burst: int
    priority: int
    state: str = "new"
    remaining: int = 0
    io_end: int = -1
    finish: int = -1
    ready_time: int = 0
    queue_level: int = 0
    quantum_used: int = 0
    ready_since: int = 0       
    first_run_time: int = -1   
    total_wait_time: int = 0   

    def __post_init__(self):
        self.remaining = self.burst
        self.queue_level = self.priority

class Simulator:
    def __init__(self, processes, interrupts, io_prob, io_range, seed,
                 quantums=None, context_switch=1, aging_threshold=20):
        self.quantums = quantums if quantums else [2, 4, 8]
        self.procs = processes
        # منع أي أولوية أكبر من عدد الطوابير
        for p in self.procs:
            p.queue_level = min(p.queue_level, len(self.quantums) - 1)

        self.interrupts = {}
        for it in interrupts:
            self.interrupts.setdefault(it["time"], []).append(it)

        self.io_prob = io_prob
        self.io_range = io_range
        self.rng = random.Random(seed)

        self.t = 0
        self.running = None
        self.last_pid = None  # آخر process استخدم الـ CPU
        self.isr_left = 0
        self.cs_left = 0
        self.events = []
        self.timeline = []
        self.cpu_busy_ticks = 0  # For CPU Utilization

        self.context_switch = context_switch
        self.aging_threshold = aging_threshold

    def move(self, p, new_state, extra=""):
        # الـ CS يصير فقط لما يتغير الـ process اللي بياخد الـ CPU
        if new_state == "running" and self.last_pid is not None and self.last_pid != p.pid:
            self.cs_left = self.context_switch
            self.events.append(f"*** Context Switch started ({self.context_switch} ticks) ***")

        self.events.append(f"{p.pid}: {p.state}->{new_state} ({extra})")
        p.state = new_state

        if new_state == "ready":
            p.ready_since = self.t  # وقت دخول الطابور الحالي

        if new_state == "running":
            if p.first_run_time == -1:
                p.first_run_time = self.t
            self.running = p
            p.quantum_used = 0
            p.ready_time = 0
            self.last_pid = p.pid
        elif self.running is p:
            self.running = None

    def get_best_process(self):
        for level in range(len(self.quantums)):
            ready_in_level = [p for p in self.procs if p.state == "ready" and p.queue_level == level]
            if ready_in_level:
                # FCFS داخل كل طابور حسب وقت الدخول
                return min(ready_in_level, key=lambda x: (x.ready_since, x.arrival))
        return None

    def step_aging(self):
        for p in self.procs:
            if p.state == "ready":
                p.ready_time += 1
                p.total_wait_time += 1
                if p.ready_time >= self.aging_threshold and p.queue_level > 0:
                    p.queue_level -= 1
                    p.ready_time = 0
                    p.ready_since = self.t
                    self.events.append(f"{p.pid}: promoted to queue {p.queue_level} (Aging)")

    def can_preempt(self):
        # الطرد مسموح فقط إذا خلص الـ CS، والعملية الجديدة نفذت tick واحد على الأقل
        return self.cs_left == 0 and self.running is not None and self.running.quantum_used > 0

    def run(self, max_ticks=10_000):
        print(f"{'t':>3} | {'CPU':<5} | {'READY (MLFQ)':<20} | {'WAITING':<14} | events")
        print("-" * 110)

        while any(p.state != "terminated" for p in self.procs):
            if self.t >= max_ticks:
                print(f"\n*** تحذير: وصلت المحاكاة للحد الأقصى ({max_ticks} tick) قبل انتهاء كل العمليات ***")
                break
            self.events = []

            for p in self.procs:
                if p.state == "new" and p.arrival <= self.t:
                    self.move(p, "ready", "admitted")
                if p.state == "waiting" and p.io_end <= self.t:
                    self.move(p, "ready", "I/O completion")

            # الـ interrupt ما بينقل العملية الجارية للـ ready، بس بيوقف الـ CPU مؤقتاً
            for it in self.interrupts.get(self.t, []):
                dur = it.get("duration", 1)
                self.events.append(f"*** INTERRUPT ({it.get('note')}) ***")
                self.isr_left += dur

            self.step_aging()

            if self.isr_left > 0:
                self.isr_left -= 1
                cpu_usage = "ISR"
            else:
                # قرار الجدولة يصير بعد انتهاء الـ ISR
                if self.running is None:
                    best = self.get_best_process()
                    if best:
                        self.move(best, "running", "dispatched")
                elif self.can_preempt():
                    best = self.get_best_process()
                    if best and best.queue_level < self.running.queue_level:
                        self.move(self.running, "ready", f"preempted by higher queue {best.queue_level}")
                        best = self.get_best_process()
                        if best:
                            self.move(best, "running", "dispatched")

                if self.cs_left > 0:
                    self.cs_left -= 1
                    cpu_usage = "CS"
                else:
                    p = self.running
                    if p:
                        self.cpu_busy_ticks += 1
                        p.remaining -= 1
                        p.quantum_used += 1

                        if p.remaining == 0:
                            p.finish = self.t + 1
                            self.move(p, "terminated", "exit")
                            cpu_usage = p.pid
                        elif p.quantum_used >= self.quantums[p.queue_level]:
                            if p.queue_level < len(self.quantums) - 1:
                                p.queue_level += 1
                            self.move(p, "ready", f"quantum expired, demoted to Q{p.queue_level}")
                            cpu_usage = p.pid
                        elif self.rng.random() < self.io_prob:
                            dur = self.rng.randint(*self.io_range)
                            p.io_end = self.t + 1 + dur
                            self.move(p, "waiting", f"I/O {dur} ticks")
                            cpu_usage = p.pid
                        else:
                            cpu_usage = p.pid
                    else:
                        cpu_usage = "idle"

            ready_txt = "[" + ", ".join(f"{p.pid}(Q{p.queue_level})" for p in self.procs if p.state == "ready") + "]"
            wait_txt = "[" + ", ".join(p.pid for p in self.procs if p.state == "waiting") + "]"
            self.timeline.append(cpu_usage)
            print(f"{self.t:>3} | {cpu_usage:<5} | {ready_txt:<20} | {wait_txt:<14} | " + " ; ".join(self.events))
            self.t += 1

    def report(self):
        done = [p for p in self.procs if p.state == "terminated"]

        print("\n" + "=" * 70)
        print("Gantt chart: " + "".join(f"|{n}" for n in self.timeline) + "|")
        print("-" * 70)
        print(f"{'PID':<5}{'Finish':<8}{'TAT':<10}{'Wait':<10}{'Resp':<10}")

        for p in sorted(self.procs, key=lambda x: x.pid):
            if p.state == "terminated":
                tat = p.finish - p.arrival
                resp = p.first_run_time - p.arrival
                print(f"{p.pid:<5}{p.finish:<8}{tat:<10}{p.total_wait_time:<10}{resp:<10}")
            else:
                print(f"{p.pid:<5}{'N/A':<8}{'N/A':<10}{p.total_wait_time:<10}{'N/A':<10}")

        if done:
            avg_tat = sum(p.finish - p.arrival for p in done) / len(done)
            avg_wait = sum(p.total_wait_time for p in done) / len(done)
            avg_resp = sum(p.first_run_time - p.arrival for p in done) / len(done)
        else:
            avg_tat = avg_wait = avg_resp = 0.0

        utilization = (self.cpu_busy_ticks / self.t) * 100 if self.t > 0 else 0

        print("-" * 70)
        if len(done) < len(self.procs):
            print(f"ملاحظة: {len(self.procs) - len(done)} عملية لم تنتهِ، والمتوسطات محسوبة على {len(done)} عملية فقط")
        print(f"Average Turnaround Time: {avg_tat:.2f}")
        print(f"Average Waiting Time:    {avg_wait:.2f}")
        print(f"Average Response Time:   {avg_resp:.2f}")
        print(f"CPU Utilization:         {utilization:.2f}%")
        print("=" * 70)

def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--processes", default="processes.json")
    ap.add_argument("--interrupts", default="interrupts.json")
    ap.add_argument("--seed", type=int, default=42, help="Random seed (default: 42 for reproducible results)")
    ap.add_argument("--io-prob", type=float, default=0.15)
    ap.add_argument("--io-min", type=int, default=2)
    ap.add_argument("--io-max", type=int, default=4)
    ap.add_argument("--max-ticks", type=int, default=10_000)
    args = ap.parse_args()

    procs = [Process(**d) for d in load_json(args.processes)]
    ints = load_json(args.interrupts)
    print(f"Random seed: {args.seed}")

    sim = Simulator(procs, ints, args.io_prob, (args.io_min, args.io_max), args.seed,
                    quantums=[2, 4, 8], context_switch=1, aging_threshold=15)
    sim.run(max_ticks=args.max_ticks)
    sim.report()

if __name__ == "__main__":
    main()
