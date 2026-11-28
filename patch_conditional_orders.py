files = [
    '/home/local-ai/Desktop/vultr/v14_multislot_engine.py',
    '/home/local-ai/Desktop/vultr/updates/v14_multislot_engine_nextgen.py'
]

old_place = """    async def place_exchange_protective_orders(self, slot: StrategySlot):
        \"\"\"Places exchange-side native conditional trigger orders (when price touches threshold -> market exit).\"\"\"
        if self.dry_run:
            return
        try:
            # 1. Exchange-Side Conditional Stop Loss: When price >= sl_price -> triggers instant Market Buy
            sl_params = {
                \"stopPrice\": slot.sl_price,
                \"rule\": 1,  # 1: trigger when price >= stopPrice (buy to close short)
                \"order_type\": \"market\",
                \"reduceOnly\": True
            }
            sl_res = await self.exchange.create_order(
                self.market, \"market\", \"buy\", slot.size, params=sl_params
            )
            slot.stop_order_id = sl_res.get(\"id\")
            dash_logger.info(f\"🛡️ [{slot.key}] Conditional Market SL armed on Gate.io: Exit if price reaches >= ${slot.sl_price:.2f} (ID: {slot.stop_order_id})\")

            # 2. Exchange-Side Conditional Take Profit: When price <= tp2_price -> triggers instant Market Buy
            tp_params = {
                \"stopPrice\": slot.tp2_price,
                \"rule\": 2,  # 2: trigger when price <= stopPrice (buy to take profit on short)
                \"order_type\": \"market\",
                \"reduceOnly\": True
            }
            tp_res = await self.exchange.create_order(
                self.market, \"market\", \"buy\", slot.size, params=tp_params
            )
            slot.tp2_order_id = tp_res.get(\"id\")
            dash_logger.info(f\"🎯 [{slot.key}] Conditional Market TP armed on Gate.io: Exit if price reaches <= ${slot.tp2_price:.2f} (ID: {slot.tp2_order_id})\")
        except Exception as e:
            logger.warning(f\"Failed placing exchange conditional orders for {slot.key}: {e}\")"""

new_place = """    async def place_exchange_protective_orders(self, slot: StrategySlot):
        \"\"\"Places exchange-side native conditional trigger orders (when price touches threshold -> market exit).\"\"\"
        if self.dry_run:
            return
        # Brief pause to ensure entry position has settled on Gate.io exchange book
        await asyncio.sleep(1.0)
        
        # 1. Exchange-Side Conditional Stop Loss: When mark price >= sl_price -> Market Buy to close short
        try:
            sl_params = {
                \"stopLossPrice\": slot.sl_price,
                \"reduceOnly\": True,
                \"price_type\": 0  # 0: latest deal price (triggers instantly on price touch)
            }
            sl_res = await self.exchange.create_order(
                self.market, \"market\", \"buy\", slot.size, params=sl_params
            )
            slot.stop_order_id = sl_res.get(\"id\")
            dash_logger.info(f\"🛡️ [{slot.key}] Conditional Market SL armed on Gate.io: Exit if price touches >= ${slot.sl_price:.2f} (ID: {slot.stop_order_id})\")
        except Exception as e:
            logger.warning(f\"Failed placing exchange conditional SL for {slot.key}: {e}\")

        # 2. Exchange-Side Conditional Take Profit: When mark price <= tp2_price -> Market Buy to close short
        try:
            tp_params = {
                \"takeProfitPrice\": slot.tp2_price,
                \"reduceOnly\": True,
                \"price_type\": 0  # 0: latest deal price
            }
            tp_res = await self.exchange.create_order(
                self.market, \"market\", \"buy\", slot.size, params=tp_params
            )
            slot.tp2_order_id = tp_res.get(\"id\")
            dash_logger.info(f\"🎯 [{slot.key}] Conditional Market TP armed on Gate.io: Exit if price touches <= ${slot.tp2_price:.2f} (ID: {slot.tp2_order_id})\")
        except Exception as e:
            logger.warning(f\"Failed placing exchange conditional TP for {slot.key}: {e}\")"""

for f_path in files:
    with open(f_path) as f:
        content = f.read()
    if old_place in content:
        content = content.replace(old_place, new_place)
        with open(f_path, 'w') as f:
            f.write(content)
        print(f"Successfully updated place_exchange_protective_orders in {f_path}")
    else:
        print(f"Pattern not found in {f_path}")
