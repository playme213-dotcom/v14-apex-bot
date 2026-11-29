from gatebot_sdk import Strategy
class UserStrategy(Strategy):
    def init(self, ctx): self.bar=0
    def next(self, ctx):
        self.bar += 1
        if self.bar == 1:
            ctx.trade.place_future_market_order(settle='usdt', contract='SOL_USDT', side='buy', leverage=3, size=10)
        elif self.bar == 3:
            p=ctx.futures.position('usdt','SOL_USDT')
            if p is not None and hasattr(p,'size') and float(p.size)>0:
                ctx.trade.place_future_limit_order(settle='usdt', contract='SOL_USDT', side='sell', leverage=3, size=3, price=float(ctx.futures.klines('SOL_USDT','1m','3m',3).items[-2].close))
        elif self.bar == 6:
            p=ctx.futures.position('usdt','SOL_USDT')
            if p is not None and hasattr(p,'size') and abs(float(p.size))>0:
                ctx.trade.place_future_market_order(settle='usdt', contract='SOL_USDT', side='sell', leverage=3, size=abs(float(p.size)))
    def notify_order(self, ctx, order):
        pass
