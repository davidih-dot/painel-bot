import asyncio
import os
import re
import time

import discord
from discord import app_commands

TOKEN = os.getenv("DISCORD_TOKEN")
IMAGE_PATH = "foto.jpg"

INTERVALO_SEGUNDOS = 5   # tempo entre as mensagens de reviver
MAX_ENVIOS = 60          # para sozinho depois de 60 envios (uns 5 min)
COOLDOWN_ANONIMO = 30    # segundos entre mensagens anônimas por pessoa

MENSAGEM_REVIVER = (
    "يَوْمًا جَمِيلًا مَلِيئًا بِالسَّعَادَةِ وَالطُّمَأْنِينَةِ وَالنَّجَاحِ. "
    "أَسْأَلُ اللَّهَ أَنْ يَحْفَظَكَ وَيُبَارِكَ فِي خُطُوَاتِكَ، "
    "وَأَنْ يَجْعَلَ الْخَيْرَ وَالسَّلَامَ رَفِيقَيْنِ لَكَ فِي كُلِّ مَكَانٍ تَذْهَبُ إِلَيْهِ. "
    "شُكْرًا لِوُجُودِكَ وَلِكُلِّ لَحْظَةٍ طَيِّبَةٍ تَجْمَعُنَا. "
    "Atamannā laka yawman jamīlan malīʾan bi-s-saʿādati wa-ṭ- by: realthomasx"
)

loops: dict[int, asyncio.Task] = {}                 # um loop por canal
ultimo_anonimo: dict[tuple[int, int], float] = {}   # só na memória, nunca é salvo


class Bot(discord.Client):
    def __init__(self):
        super().__init__(intents=discord.Intents.default())
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        await self.tree.sync()


bot = Bot()


def build_painel_embed() -> discord.Embed:
    return discord.Embed(
        title="⚙️ Painel",
        description=(
            "Só você está vendo este painel.\n\n"
            f"👀 **Começar**: manda a mensagem e a foto a cada {INTERVALO_SEGUNDOS} segundos.\n"
            "🪓 **Mensagem anônima**: o bot entrega o recado sem mostrar quem mandou.\n"
            "🛑 **Parar**: para o envio automático."
        ),
        color=discord.Color.dark_purple(),
    )


async def obter_contexto(user_id: int, channel_id: int):
    """Retorna (canal, membro) se a pessoa puder falar no canal."""
    try:
        channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
        member = await channel.guild.fetch_member(user_id)
    except (discord.HTTPException, AttributeError):
        return None, None

    perms = channel.permissions_for(member)
    pode_enviar = (
        perms.send_messages_in_threads
        if isinstance(channel, discord.Thread)
        else perms.send_messages
    )
    if not (perms.view_channel and pode_enviar):
        return None, None
    return channel, member


async def reviver(channel):
    try:
        for _ in range(MAX_ENVIOS):
            if os.path.exists(IMAGE_PATH):
                file = discord.File(IMAGE_PATH, filename="foto.jpg")
                await channel.send(MENSAGEM_REVIVER, file=file)
            else:
                await channel.send(MENSAGEM_REVIVER)
            await asyncio.sleep(INTERVALO_SEGUNDOS)
    except discord.HTTPException as e:
        print(f"Erro ao enviar no canal {channel.id}: {e}")
    finally:
        if loops.get(channel.id) is asyncio.current_task():
            del loops[channel.id]


async def achar_membro(guild: discord.Guild, texto: str):
    """Aceita menção, ID ou nome exato."""
    match = re.fullmatch(r"<@!?(\d+)>|(\d{17,20})", texto)
    try:
        if match:
            return await guild.fetch_member(int(match.group(1) or match.group(2)))
        nome = texto.lstrip("@").casefold()
        if not nome:
            return None
        for m in await guild.query_members(query=nome, limit=10):
            if nome in (m.name.casefold(), m.display_name.casefold()):
                return m
    except (discord.HTTPException, asyncio.TimeoutError):
        pass
    return None


class AnonymousMessageModal(discord.ui.Modal, title="Mensagem anônima 🪓"):
    destinatario = discord.ui.TextInput(
        label="Para quem? (nome, @ ou ID - opcional)",
        placeholder="Ex: @Fulano ou deixe em branco",
        required=False,
        max_length=100,
    )
    conteudo = discord.ui.TextInput(
        label="Sua mensagem anônima",
        style=discord.TextStyle.paragraph,
        placeholder="Escreva aqui...",
        required=True,
        max_length=1500,
    )

    def __init__(self, channel_id: int):
        super().__init__()
        self.channel_id = channel_id

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)

        async def responder(texto):
            await interaction.followup.send(texto, ephemeral=True)

        channel, member = await obter_contexto(interaction.user.id, self.channel_id)
        if channel is None:
            return await responder("❌ Você ou o bot não têm acesso a esse canal.")

        chave = (channel.guild.id, member.id)
        espera = COOLDOWN_ANONIMO - (time.monotonic() - ultimo_anonimo.get(chave, -COOLDOWN_ANONIMO))
        if espera > 0:
            return await responder(f"⏳ Espere {int(espera) + 1}s para mandar outra.")
        ultimo_anonimo[chave] = time.monotonic()

        embed = discord.Embed(
            title="💌 Chegou uma mensagem anônima",
            description=self.conteudo.value,
            color=discord.Color.random(),
        )
        embed.set_footer(text="Envio anônimo")

        alvo = None
        alvo_texto = self.destinatario.value.strip()
        if alvo_texto:
            alvo = await achar_membro(channel.guild, alvo_texto)
            embed.add_field(name="Para:", value=alvo.mention if alvo else alvo_texto, inline=False)
            if alvo:
                embed.set_thumbnail(url=alvo.display_avatar.url)

        try:
            # channel.send sai no nome do bot, sem ligação com quem escreveu
            msg = await channel.send(
                content=alvo.mention if alvo else None,
                embed=embed,
                # nunca marca @everyone nem cargos
                allowed_mentions=discord.AllowedMentions(
                    everyone=False, roles=False, users=[alvo] if alvo else False
                ),
            )
        except discord.HTTPException:
            ultimo_anonimo.pop(chave, None)
            return await responder("❌ Não consegui enviar. Veja as permissões do bot.")

        aviso = ""
        # manda também na DM da pessoa, se ela puder ver o canal
        if alvo and not alvo.bot and channel.permissions_for(alvo).view_channel:
            try:
                await alvo.send(f"Mensagem anônima pra você: {msg.jump_url}", embed=embed)
                aviso = " Também mandei na DM da pessoa."
            except discord.HTTPException:
                aviso = " A DM da pessoa está fechada, então ficou só no canal."

        await responder(f"✅ Enviada! {msg.jump_url}{aviso}")


class PainelView(discord.ui.View):
    def __init__(self, channel_id: int):
        super().__init__(timeout=None)
        self.channel_id = channel_id

    async def checar_acesso(self, interaction: discord.Interaction):
        channel, _ = await obter_contexto(interaction.user.id, self.channel_id)
        if channel is None:
            await interaction.response.send_message(
                "❌ Você ou o bot não têm acesso a esse canal.", ephemeral=True
            )
        return channel

    @discord.ui.button(label="Começar", emoji="👀", style=discord.ButtonStyle.success)
    async def comecar_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = await self.checar_acesso(interaction)
        if channel is None:
            return
        if channel.id in loops:
            return await interaction.response.send_message("👀 Já está rodando aí!", ephemeral=True)

        loops[channel.id] = asyncio.create_task(reviver(channel))
        await interaction.response.send_message(
            f"👀 **Ativado** em {channel.mention}: a cada {INTERVALO_SEGUNDOS}s, "
            f"até {MAX_ENVIOS} mensagens.",
            ephemeral=True,
        )

    @discord.ui.button(label="Mensagem anônima", emoji="🪓", style=discord.ButtonStyle.primary)
    async def anonimo_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(AnonymousMessageModal(self.channel_id))

    @discord.ui.button(label="Parar", emoji="🛑", style=discord.ButtonStyle.danger)
    async def parar_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = await self.checar_acesso(interaction)
        if channel is None:
            return
        task = loops.pop(channel.id, None)
        if task:
            task.cancel()
            texto = "🛑 Parado neste canal."
        else:
            texto = "Não tem nada rodando aí."
        await interaction.response.send_message(texto, ephemeral=True)


@bot.event
async def on_ready():
    print(f"Bot online como {bot.user}")


@bot.tree.command(name="painel", description="Abre o painel (só você vê).")
@app_commands.guild_only()
async def painel(interaction: discord.Interaction):
    await interaction.response.send_message(
        embed=build_painel_embed(),
        view=PainelView(interaction.channel_id),
        ephemeral=True,
    )


if not TOKEN:
    raise RuntimeError("Defina DISCORD_TOKEN antes de iniciar.")

bot.run(TOKEN)
