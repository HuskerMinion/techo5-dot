// SPDX-License-Identifier: GPL-2.0
/*
 * t5_dsphold: hold the MT8512's HiFi DSP core in reset, and turn its power domain off, at every restart. For the
 * Echo Dot 4th gen with clock (ganache) on Amazon's own 4.9.77+ kernel, loader and drivers.
 *
 * At a restart Amazon's driver (mt8512_dsp_fw_load.c) asks the DSP to stop, can time out ("dsp wait timed out!",
 * "Shutdown DSP fail: -11"), and then leaves it powered and running. The next start sometimes finds damaged memory.
 *
 * Loading this changes nothing in the DSP; it only keeps the domain's four clocks on. It acts in the restart handler,
 * after every driver's own shutdown and just before the watchdog resets the chip. A watchdog reset that no restart
 * asked for never gets here.
 *
 * hold=1 (default): RUNSTALL, BRESET and DRESET set, then the domain off.
 * hold=0: the same power cycle and reading without the hold, to compare against.
 *
 * The line it prints last goes to console-ramoops: "RESET_SW left" is what the stock stop left behind.
 * The register sequences follow the kernel's own mtk-scpsys.c.
 */
#include <linux/clk.h>
#include <linux/delay.h>
#include <linux/io.h>
#include <linux/mfd/syscon.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/reboot.h>
#include <linux/regmap.h>

static int hold = 1;
module_param(hold, int, 0444);

#define SPM_PHYS	0x10006000
#define SPM_STA		0x180
#define SPM_STA2	0x184
#define SPM_DSP_CON	0x37c
#define STA_DSP		BIT(17)
#define PWR_RST_B	BIT(0)
#define PWR_ISO		BIT(1)
#define PWR_ON		BIT(2)
#define PWR_ON_2ND	BIT(3)
#define PWR_CLK_DIS	BIT(4)
#define SRAM_PDN	GENMASK(11, 8)
#define SRAM_ACK	GENMASK(15, 12)
#define PROT_SET	0x2a0
#define PROT_CLR	0x2a4
#define PROT_STA	0x228
#define PROT_1		(BIT(7) | BIT(10) | BIT(11))
#define PROT_2		(BIT(1) | BIT(24))
#define CFG_PHYS	0x10018000
#define RESET_SW	0x24
#define RST_HOLD	(BIT(0) | BIT(1) | BIT(3))	/* BRESET, DRESET, RUNSTALL */
#define SRAM_PHYS	0x00110000

static void __iomem *spm, *cfg, *sram;
static struct regmap *infra;
static struct clk *clks[4];
static const char * const clk_names[4] = { "dsp", "dsp1", "dsp-0", "dsp-1" };

static int wait_reg(void __iomem *a, u32 mask, u32 want)
{
	int i;

	for (i = 0; i < 1000; i++) {
		if ((readl(a) & mask) == want)
			return 0;
		udelay(10);
	}
	return -ETIMEDOUT;
}

static int prot(bool on, u32 mask)
{
	u32 v = 0;
	int i;

	regmap_write(infra, on ? PROT_SET : PROT_CLR, mask);
	for (i = 0; i < 1000; i++) {
		regmap_read(infra, PROT_STA, &v);
		if ((v & mask) == (on ? mask : 0))
			return 0;
		udelay(10);
	}
	return -ETIMEDOUT;
}

static int power_on(void)
{
	u32 v;
	int r;

	r = prot(true, PROT_1);
	if (!r)
		r = prot(true, PROT_2);
	if (r)
		return r;
	v = readl(spm + SPM_DSP_CON) | PWR_ON;
	writel(v, spm + SPM_DSP_CON);
	v |= PWR_ON_2ND;
	writel(v, spm + SPM_DSP_CON);
	r = wait_reg(spm + SPM_STA, STA_DSP, STA_DSP);
	if (!r)
		r = wait_reg(spm + SPM_STA2, STA_DSP, STA_DSP);
	if (r)
		return r;
	v &= ~PWR_CLK_DIS;
	writel(v, spm + SPM_DSP_CON);
	v &= ~PWR_ISO;
	writel(v, spm + SPM_DSP_CON);
	v |= PWR_RST_B;
	writel(v, spm + SPM_DSP_CON);
	v &= ~SRAM_PDN;
	writel(v, spm + SPM_DSP_CON);
	r = wait_reg(spm + SPM_DSP_CON, SRAM_ACK, 0);
	if (!r)
		r = prot(false, PROT_2);
	if (!r)
		r = prot(false, PROT_1);
	return r;
}

static int power_off(void)
{
	u32 v;
	int r;

	r = prot(true, PROT_1);
	if (!r)
		r = prot(true, PROT_2);
	if (r)
		return r;
	v = readl(spm + SPM_DSP_CON) | SRAM_PDN;
	writel(v, spm + SPM_DSP_CON);
	r = wait_reg(spm + SPM_DSP_CON, SRAM_ACK, SRAM_ACK);
	if (r)
		return r;
	v |= PWR_ISO;
	writel(v, spm + SPM_DSP_CON);
	v &= ~PWR_RST_B;
	writel(v, spm + SPM_DSP_CON);
	v |= PWR_CLK_DIS;
	writel(v, spm + SPM_DSP_CON);
	v &= ~PWR_ON;
	writel(v, spm + SPM_DSP_CON);
	v &= ~PWR_ON_2ND;
	writel(v, spm + SPM_DSP_CON);
	r = wait_reg(spm + SPM_STA, STA_DSP, 0);
	return r ? r : wait_reg(spm + SPM_STA2, STA_DSP, 0);
}

/* One CPU left, interrupts off, every driver shut down (or, after a panic, not). Every wait here is bounded, so the
 * restart itself always goes on. */
static int hold_restart(struct notifier_block *nb, unsigned long how, void *cmd)
{
	bool on = readl(spm + SPM_STA) & readl(spm + SPM_STA2) & STA_DSP;
	u32 left = 0, now = 0, vec = 0;
	int r = 0, off;

	if (!on)
		r = power_on();
	if (!r) {
		left = readl(cfg + RESET_SW);
		if (hold)
			writel(left | RST_HOLD, cfg + RESET_SW);
		now = readl(cfg + RESET_SW);
		vec = readl(sram);
	}
	off = power_off();
	pr_emerg("t5_dsphold: domain was %s, RESET_SW left %08x now %08x, vector %08x, hold=%d, on %d off %d\n",
		 on ? "ON" : "off", left, now, vec, hold, r, off);
	return NOTIFY_DONE;
}

static struct notifier_block hold_nb = {
	.notifier_call = hold_restart,
	.priority = 200,		/* before mtk_wdt's 128 */
};

static void release(int n)
{
	while (n--) {
		clk_disable_unprepare(clks[n]);
		clk_put(clks[n]);
	}
	if (sram)
		iounmap(sram);
	if (cfg)
		iounmap(cfg);
	if (spm)
		iounmap(spm);
}

static int __init hold_init(void)
{
	struct device_node *np = of_find_compatible_node(NULL, NULL, "mediatek,mt8512-scpsys");
	int i = 0, r;

	if (!np)
		return -ENODEV;
	infra = syscon_regmap_lookup_by_phandle(np, "infracfg");
	if (IS_ERR(infra)) {
		of_node_put(np);
		return PTR_ERR(infra);
	}
	spm = ioremap(SPM_PHYS, 0x1000);
	cfg = ioremap(CFG_PHYS, 0x1000);
	sram = ioremap(SRAM_PHYS, 4);
	r = spm && cfg && sram ? 0 : -ENOMEM;
	/* clocks cannot be prepared in the handler, so they are held from here on */
	for (; !r && i < 4; i++) {
		clks[i] = of_clk_get_by_name(np, clk_names[i]);
		if (IS_ERR(clks[i])) {
			r = PTR_ERR(clks[i]);
			break;
		}
		r = clk_prepare_enable(clks[i]);
		if (r) {
			clk_put(clks[i]);
			break;
		}
	}
	of_node_put(np);
	if (!r)
		r = register_restart_handler(&hold_nb);
	if (r)
		release(i);
	else
		pr_info("t5_dsphold: ready, hold=%d\n", hold);
	return r;
}
module_init(hold_init);

static void __exit hold_exit(void)
{
	unregister_restart_handler(&hold_nb);
	release(4);
}
module_exit(hold_exit);

MODULE_LICENSE("GPL v2");
MODULE_DESCRIPTION("Hold the MT8512 HiFi DSP in reset over a restart");
