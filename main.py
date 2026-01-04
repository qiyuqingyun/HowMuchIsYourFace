from astrbot.api.event import filter, AstrMessageEvent, MessageEventResult
from astrbot.api.star import Context, Star, register
from astrbot.api import logger, AstrBotConfig
import astrbot.api.message_components as Comp
import hashlib
import random
import time
import httpx

@register("HowMuchIsYourFace", "qiyuqingyun", "头像值多少钱？让 AstrBot 来给你估个价！", "v1.1")
class HowMuchIsYourFace(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config

    async def _get_ai_comment(self, image_url: str) -> str:
        '''调用 OpenAI 格式接口获取 AI 评价'''
        if not self.config.get("use_ai", False):
            return ""
        
        ai_cfg = self.config.get("ai_config", {})
        api_key = ai_cfg.get("api_key")
        base_url = ai_cfg.get("base_url", "https://api.openai.com/v1").rstrip("/")
        model = ai_cfg.get("model", "gpt-4o-mini")
        prompt = ai_cfg.get("prompt", "请评价这张头像")

        if not api_key:
            logger.warning("AI 评价已开启但未配置 API Key")
            return ""

        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                payload = {
                    "model": model,
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": prompt},
                                {
                                    "type": "image_url",
                                    "image_url": {"url": image_url}
                                }
                            ]
                        }
                    ],
                    "max_tokens": 100
                }
                headers = {
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json"
                }
                response = await client.post(f"{base_url}/chat/completions", json=payload, headers=headers)
                response.raise_for_status()
                result = response.json()
                return result["choices"][0]["message"]["content"].strip()
        except Exception as e:
            logger.error(f"AI 评价调用失败: {e}")
            return ""

    @filter.command("头像估值")
    async def valuation(self, event: AstrMessageEvent):
        '''头像估值指令。支持 @某人、输入QQ号或直接发送。'''
        
        target_qq = None
        target_url = None
        target_name = event.get_sender_name()
        
        # 1. 解析消息链，识别 At
        message_chain = event.get_messages()
        for comp in message_chain:
            if isinstance(comp, Comp.At):
                target_qq = comp.qq
                break

        # 2. 如果没有 At，检查指令参数（QQ号）
        if not target_qq:
            # 提取指令后的纯文本参数
            params = event.message_str.replace("头像估值", "").strip()
            if params.isdigit():
                target_qq = params
                target_name = f"QQ({target_qq})" # 初始名称设为 QQ 号
            elif not params:
                # 3. 兜底：发送者自己
                target_qq = event.get_sender_id()
                target_name = event.get_sender_name()

        # 4. 尝试获取更详细的名称 (仅限 QQ 平台)
        if target_qq and event.get_platform_name() == "aiocqhttp":
            try:
                from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_message_event import AiocqhttpMessageEvent
                if isinstance(event, AiocqhttpMessageEvent):
                    bot = event.bot
                    # 优先尝试获取群成员信息
                    if event.message_obj.group_id:
                        try:
                            member_info = await bot.api.get_group_member_info(
                                group_id=int(event.message_obj.group_id), 
                                user_id=int(target_qq)
                            )
                            if member_info:
                                target_name = member_info.get('card') or member_info.get('nickname') or target_name
                        except:
                            pass # 不在群里，继续尝试查陌生人信息
                    
                    # 如果还是初始名称或 QQ 号格式，尝试查陌生人信息
                    if target_name.startswith("QQ("):
                        try:
                            user_info = await bot.api.get_stranger_info(user_id=int(target_qq))
                            if user_info:
                                target_name = user_info.get('nickname') or target_name
                        except:
                            pass # 彻底查不到，保持 QQ(号码) 格式
            except Exception as e:
                # 只有发生非预期的严重错误才记录
                logger.debug(f"获取用户信息跳过: {e}")

        # 5. 构造头像 URL (如果是 QQ)
        if target_qq and not target_url:
            target_url = f"http://q.qlogo.cn/headimg_dl?dst_uin={target_qq}&spec=640"

        if not target_url:
            yield event.plain_result("❌ 无法获取到有效的头像或图片，请检查输入。")
            return

        # 6. 核心估值逻辑 (基于 Hash 的确定性随机)
        # 使用 URL + 日期作为种子，保证同一张图每天结果一致
        date_str = time.strftime("%Y-%m-%d")
        seed = f"{target_url}_{date_str}"
        h = hashlib.md5(seed.encode()).hexdigest()
        random.seed(int(h, 16))
        
        # 随机生成一个价格区间
        price = random.uniform(0.01, 99999999.99)
        
        # 优先尝试 AI 评价
        comment = await self._get_ai_comment(target_url)
        
        # 如果 AI 评价失败或未开启，使用普通点评
        if not comment:
            comments = self.config.get("valuation_comments", [])
            if not comments:
                comments = ["这头像散发着一股像素级的贫穷气息... 💸"]
            comment = random.choice(comments)

        # 7. 构造回复消息链
        result_chain = [
            Comp.At(qq=event.get_sender_id()),
            Comp.Plain(f"\n🔍 正在为【{target_name}】进行专业鉴定...\n"),
            Comp.Image.fromURL(target_url),
            Comp.Plain(f"\n💰 估值结果：￥{price:,.2f}\n"),
            Comp.Plain(f"📝 专家点评：{comment}")
        ]
        
        yield event.chain_result(result_chain)

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def on_group_member_change(self, event: AstrMessageEvent):
        '''监听群成员增加/减少事件'''
        raw_message = event.message_obj.raw_message
        if not isinstance(raw_message, dict) or raw_message.get("post_type") != "notice":
            return

        notice_type = raw_message.get("notice_type")
        if notice_type not in ["group_increase", "group_decrease"]:
            return

        target_qq = str(raw_message.get("user_id"))
        group_id = raw_message.get("group_id")
        
        welcome_text = self.config.get("welcome_msg", "欢迎新大佬入群")
        leave_text = self.config.get("leave_msg", "一位群友悄悄离开了")
        action_text = welcome_text if notice_type == "group_increase" else leave_text
        
        # 获取名字
        target_name = f"QQ({target_qq})"
        if event.get_platform_name() == "aiocqhttp":
            try:
                from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_message_event import AiocqhttpMessageEvent
                if isinstance(event, AiocqhttpMessageEvent):
                    bot = event.bot
                    user_info = await bot.api.get_stranger_info(user_id=int(target_qq))
                    if user_info:
                        target_name = user_info.get('nickname') or target_name
            except:
                pass

        # 估值逻辑
        target_url = f"http://q.qlogo.cn/headimg_dl?dst_uin={target_qq}&spec=640"
        date_str = time.strftime("%Y-%m-%d")
        seed = f"{target_url}_{date_str}"
        h = hashlib.md5(seed.encode()).hexdigest()
        random.seed(int(h, 16))
        price = random.uniform(0.01, 99999999.99)
        
        # 优先尝试 AI 评价
        comment = await self._get_ai_comment(target_url)
        
        if not comment:
            comments = self.config.get("valuation_comments", ["鉴定完毕，是位有品位的群友。"])
            comment = random.choice(comments)

        # 构造回复 (不 @ 人)
        result_chain = [
            Comp.Plain(f"📢 {action_text}！\n"),
            Comp.Plain(f"🔍 顺便为【{target_name}】的头像做个鉴定：\n"),
            Comp.Image.fromURL(target_url),
            Comp.Plain(f"\n💰 估值结果：￥{price:,.2f}\n"),
            Comp.Plain(f"📝 专家点评：{comment}")
        ]
        
        yield event.chain_result(result_chain)

    async def terminate(self):
        pass
