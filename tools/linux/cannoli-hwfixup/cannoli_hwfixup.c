// SPDX-License-Identifier: GPL-2.0
/*
 * cannoli_hwfixup: the Echo Dot 5th gen's ring, speaker amplifier and microphone converter on a slot-B
 * (recovery) boot.
 *
 * Every device tree in cannoli's FIT ships the board's I2C parts with status "disabled", beside the
 * alternatives other board revisions carry, and Amazon's U-Boot enables the ones this board has as it
 * boots. On a recovery boot it skips that ("recovery boot mode detected, skipping LEDS"), and slot B is
 * booted as cannoli-pvt-aluminum-recovery, so Linux there has no ring, no amplifier and no ADC, and the
 * sound card defers for good on ETDM1_IN. The tree is signed and this kernel has no overlays.
 *
 * So the devices are made here, the way the I2C core makes them from the tree (of_i2c_get_board_info,
 * i2c_new_client_device), each with its own node: the drivers read their properties from it (the ring's
 * twelve modules, the codecs' settings), and the sound card, which names the codecs by phandle, finds
 * them once they bind. The node's status is not looked at again after the bus has been populated.
 *
 * nodes= names the parts, by path; the default is the DVT/PVT aluminum board's amplifier and converter
 * (either amplifier, either converter below). A node already populated, or whose address is
 * taken, is left alone.
 *
 * Boards differ in their microphone converter: a TI TLV320ADC5140 at 4-004c or an AKM AK5704 at
 * 4-0010. An entry may list alternatives ('|'); the first that answers a one-byte read is made. If it
 * is not the first, the sound card's links to the first are pointed at it before it is made.
 *
 * They differ in their amplifier too: the Maxim MAX98396 at 3-0038, or a TI TAS2764 at 3-003e (the
 * tree's tas2764_1_dac; Fire OS binds tas2764 there and leaves max98396 disabled). Both share
 * one reset line, which U-Boot leaves asserted on a recovery boot, so an amplifier would not answer: the
 * alternatives' reset lines (reset-gpio, maxim,reset-gpio) are driven high (out of reset, as Fire OS
 * leaves them) while they are asked, and left high for the chosen driver, which resets the chip itself.
 *
 * The ring's chip differs between boards at the same address: an ISSI IS31FL3246 on the first unit, a
 * TI LP5036 on others (#780), and the tree has an AW21036 too. Either driver binds to either chip,
 * neither reads an ID, and the wrong one leaves the ring dark, so ring= picks it: "auto" (the default)
 * reads the chip (find_ring), a path brings up that node, "none" none. A ring named in nodes= stands.
 * Nothing is written to a chip before its driver has it.
 */
#include <linux/delay.h>
#include <linux/gpio.h>
#include <linux/i2c.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/of_gpio.h>
#include <linux/of_platform.h>
#include <linux/platform_device.h>
#include <linux/regulator/consumer.h>
#include <linux/slab.h>
#include <linux/string.h>

#include "ring_id.h"

#define MAX_NODES 8
#define MAX_ALTS 4

static char *nodes[MAX_NODES] = {
	"/soc/i2c@11007000/max98396@38|/soc/i2c@11007000/tas2764@3e",
	"/soc/i2c@11008000/tlv320adc5140@4c|/soc/i2c@11008000/ak5704@10",
};
static int nnodes = 2;
module_param_array(nodes, charp, &nnodes, 0444);
MODULE_PARM_DESC(nodes, "device tree paths of the I2C parts to bring up; '|' between alternatives");

static char *ring = "auto";
module_param(ring, charp, 0444);
MODULE_PARM_DESC(ring, "the ring's node: auto (read the chip), a device tree path, or none");

#define RING_BUS "/soc/i2c@10019100"

static struct i2c_client *made[MAX_NODES + 1];

/* The DAI and codec name each alternative's driver registers (the card names its codec by phandle). */
static const struct {
	const char *compatible;
	const char *dai;
	const char *name;
} codec_dais[] = {
	{ "ti,tlv320adc5140", "tlv320adc5140-codec-a", "tlv320adc5140_1" },
	{ "akm,ak5704", "ak5704-aif-a", "ak5704-codec-a" },
	{ "maxim,max98396", "max98396-aif1-a", "max98396_1-dac" },
	{ "ti,tas2764", "tas2764 ASI1", "tas2764_1-dac" },
};

/* The reset lines a part's driver takes; driven high (out of reset) while it is asked. */
static const char *const reset_props[] = { "reset-gpio", "maxim,reset-gpio" };

#define MAX_RESETS (MAX_ALTS * ARRAY_SIZE(reset_props))

/* Takes alts' reset lines out of reset; *n gets how many were requested here, to free after. */
static void resets_release(struct device_node **alts, int nalts, int *gpios, int *n)
{
	int i, j, k;

	*n = 0;
	for (i = 0; i < nalts; i++) {
		for (j = 0; j < ARRAY_SIZE(reset_props); j++) {
			int g = of_get_named_gpio(alts[i], reset_props[j], 0);
			bool dup = false;

			if (!gpio_is_valid(g))
				continue;
			for (k = 0; k < *n; k++)
				dup |= gpios[k] == g;
			if (dup || *n >= MAX_RESETS)
				continue;
			if (gpio_request_one(g, GPIOF_OUT_INIT_HIGH, "cannoli-hwfixup")) {
				pr_info("cannoli_hwfixup: %pOF: reset gpio %d busy, left as it is\n", alts[i], g);
				continue;
			}
			pr_info("cannoli_hwfixup: %pOF: reset gpio %d high\n", alts[i], g);
			gpios[(*n)++] = g;
		}
	}
	if (*n)
		usleep_range(5000, 6000);
}

/* Frees the lines; their value stays (high), for the driver that takes them next. */
static void resets_free(int *gpios, int n)
{
	while (n--)
		gpio_free(gpios[n]);
}

static struct i2c_adapter *bus_of(struct device_node *np)
{
	struct device_node *bus = of_get_parent(np);
	struct i2c_adapter *adap = bus ? of_find_i2c_adapter_by_node(bus) : NULL;

	of_node_put(bus);
	return adap;
}

/* Turns reset-adc on for the probe. NULL: no supply, or already on and left alone. */
static struct regulator *supply_on(struct device_node *np, struct platform_device **holder)
{
	struct platform_device *pdev;
	struct regulator *reg;

	*holder = NULL;
	if (!of_find_property(np, "reset-adc-regulator-supply", NULL))
		return NULL;
	pdev = platform_device_alloc("cannoli-hwfixup-probe", PLATFORM_DEVID_AUTO);
	if (!pdev)
		return NULL;
	pdev->dev.of_node = of_node_get(np);	/* put when the device is released */
	pdev->driver_override = kstrdup("none", GFP_KERNEL);	/* no driver binds to it */
	if (!pdev->driver_override) {
		platform_device_put(pdev);
		return NULL;
	}
	if (platform_device_add(pdev)) {
		platform_device_put(pdev);
		return NULL;
	}
	reg = regulator_get_optional(&pdev->dev, "reset-adc-regulator");
	if (!IS_ERR(reg) && regulator_is_enabled(reg) > 0) {
		regulator_put(reg);
		platform_device_unregister(pdev);
		return NULL;
	}
	if (IS_ERR(reg) || regulator_enable(reg)) {
		if (!IS_ERR(reg))
			regulator_put(reg);
		platform_device_unregister(pdev);
		return NULL;
	}
	/* Time out of reset on top of the supply's startup delay. */
	usleep_range(5000, 6000);
	*holder = pdev;
	return reg;
}

static void supply_off(struct regulator *reg, struct platform_device *holder)
{
	if (reg) {
		regulator_disable(reg);
		regulator_put(reg);
	}
	if (holder)
		platform_device_unregister(holder);
}

static bool answers(struct device_node *np)
{
	struct i2c_adapter *adap = bus_of(np);
	union i2c_smbus_data data;
	u32 addr;
	bool ok = false;

	if (adap && !of_property_read_u32(np, "reg", &addr))
		ok = i2c_smbus_xfer(adap, addr, 0, I2C_SMBUS_READ, 0, I2C_SMBUS_BYTE_DATA, &data) >= 0;
	if (adap)
		i2c_put_adapter(adap);
	return ok;
}

/* The old value is not freed: it may be in the boot-time tree. */
static void set_string(struct device_node *np, const char *name, const char *value)
{
	struct property *prop = of_find_property(np, name, NULL);
	char *v;

	if (!prop)
		return;
	v = kstrdup(value, GFP_KERNEL);
	if (!v)
		return;
	prop->value = v;
	prop->length = strlen(v) + 1;
}

/*
 * Points the thermal zones whose one sensor is was at now (amp_temp names max98396; U-Boot points it at
 * tas2764 on the boards that have one). tas2764's probe fails without a zone that names it ("failed to
 * register the thermal sensor -19"), and the lookup reads the tree when the sensor registers, so the
 * zone, registered at boot with no sensor bound, takes the amplifier then.
 */
static void relink_thermal(struct device_node *was, struct device_node *now)
{
	struct device_node *zones, *zone;
	struct property *prop;

	if (!was->phandle || !now->phandle)
		return;
	zones = of_find_node_by_path("/thermal-zones");
	if (!zones)
		return;
	for_each_child_of_node(zones, zone) {
		prop = of_find_property(zone, "thermal-sensors", NULL);
		if (!prop || prop->length != sizeof(__be32) || be32_to_cpup(prop->value) != was->phandle)
			continue;
		*(__be32 *)prop->value = cpu_to_be32(now->phandle);
		pr_info("cannoli_hwfixup: thermal zone %pOFn now senses %pOF\n", zone, now);
	}
	of_node_put(zones);
}

/* Points the card's links from was to now, in place, under the card's lock. */
static void relink(struct device_node *was, struct device_node *now)
{
	struct device_node *card;
	struct platform_device *pdev;
	const char *dai = NULL, *cname = NULL;
	struct property *prop;
	size_t i;

	for (i = 0; i < ARRAY_SIZE(codec_dais); i++) {
		if (of_device_is_compatible(now, codec_dais[i].compatible)) {
			dai = codec_dais[i].dai;
			cname = codec_dais[i].name;
		}
	}
	if (!dai || !now->phandle) {
		pr_warn("cannoli_hwfixup: %pOF: no DAI or phandle known; the card is left as it is\n", now);
		return;
	}
	relink_thermal(was, now);
	card = of_find_node_by_path("/sound");
	if (!card)
		return;
	pdev = of_find_device_by_node(card);
	if (pdev)
		device_lock(&pdev->dev);
	for_each_property_of_node(card, prop) {
		size_t len = strlen(prop->name);
		const char *suffix = "-audio-codec";
		char link[96];

		if (len <= strlen(suffix) || strcmp(prop->name + len - strlen(suffix), suffix) ||
		    prop->length != sizeof(__be32) || be32_to_cpup(prop->value) != was->phandle)
			continue;
		if (len - strlen(suffix) >= sizeof(link) - 20)
			continue;
		memcpy(link, prop->name, len - strlen(suffix));
		link[len - strlen(suffix)] = '\0';
		{
			char name[128];

			snprintf(name, sizeof(name), "%s-codec-dai-name", link);
			set_string(card, name, dai);
			snprintf(name, sizeof(name), "%s-audio-codec-name", link);
			set_string(card, name, cname);
		}
		*(__be32 *)prop->value = cpu_to_be32(now->phandle);
		pr_info("cannoli_hwfixup: %s now names %pOF (%s)\n", prop->name, now, dai);
	}
	if (pdev) {
		device_unlock(&pdev->dev);
		put_device(&pdev->dev);
	}
	of_node_put(card);
}

/* The node for an entry: the first alternative that answers. *first: the first, held, if not it. */
static struct device_node *choose(char *entry, struct device_node **first)
{
	struct device_node *alts[MAX_ALTS], *pick = NULL;
	struct platform_device *holder;
	struct regulator *reg;
	char *s = entry, *path;
	int gpios[MAX_RESETS], ngpios;
	int n = 0, i;

	*first = NULL;
	if (!strchr(entry, '|'))
		return of_find_node_by_path(entry);
	entry = kstrdup(entry, GFP_KERNEL);
	if (!entry)
		return NULL;
	s = entry;
	while ((path = strsep(&s, "|")) && n < MAX_ALTS) {
		alts[n] = of_find_node_by_path(path);
		if (!alts[n])
			pr_warn("cannoli_hwfixup: %s: no such node\n", path);
		else
			n++;
	}
	kfree(entry);
	if (n == 0)
		return NULL;
	reg = supply_on(alts[0], &holder);
	resets_release(alts, n, gpios, &ngpios);
	for (i = 0; i < n && !pick; i++) {
		if (answers(alts[i]))
			pick = alts[i];
	}
	resets_free(gpios, ngpios);
	supply_off(reg, holder);
	if (pick) {
		pr_info("cannoli_hwfixup: %pOF answers\n", pick);
	} else {
		pr_warn("cannoli_hwfixup: none of %pOF's alternatives answers; bringing it up\n", alts[0]);
		pick = alts[0];
	}
	for (i = 0; i < n; i++) {
		if (alts[i] == pick)
			continue;
		if (i == 0 && pick != alts[0])
			*first = alts[0];
		else
			of_node_put(alts[i]);
	}
	return pick;
}

/* Takes np's reference. */
static struct i2c_client *bring_up(struct device_node *np)
{
	struct i2c_adapter *adap;
	struct i2c_board_info info;
	struct i2c_client *client;
	int ret;

	if (of_node_check_flag(np, OF_POPULATED)) {
		pr_info("cannoli_hwfixup: %pOF: already populated\n", np);
		of_node_put(np);
		return NULL;
	}
	adap = bus_of(np);
	if (!adap) {
		pr_warn("cannoli_hwfixup: %pOF: its bus has no adapter\n", np);
		of_node_put(np);
		return NULL;
	}

	ret = of_i2c_get_board_info(&adap->dev, np, &info);
	if (ret) {
		pr_warn("cannoli_hwfixup: %pOF: no board info (%d)\n", np, ret);
		goto out;
	}
	client = i2c_new_client_device(adap, &info);
	if (IS_ERR(client)) {
		pr_warn("cannoli_hwfixup: %pOF: device not made (%ld)\n", np, PTR_ERR(client));
		client = NULL;
		goto out;
	}
	of_node_set_flag(np, OF_POPULATED);
	pr_info("cannoli_hwfixup: %pOF -> %s (%s)\n", np, dev_name(&client->dev), info.type);
	i2c_put_adapter(adap);
	return client;	/* the client holds np now */
out:
	i2c_put_adapter(adap);
	of_node_put(np);
	return NULL;
}

static int ring_read(struct i2c_adapter *adap, u16 addr, u8 reg)
{
	union i2c_smbus_data d;
	int ret = i2c_smbus_xfer(adap, addr, 0, I2C_SMBUS_READ, reg, I2C_SMBUS_BYTE_DATA, &d);

	return ret < 0 ? ret : d.byte;
}

/*
 * find_ring: the ring's node. An LP5036 at 0x30-0x33 (0x31, its address on the boards seen, first) is
 * taken by its registers (ring_is_lp5036); anything else is the first unit's IS31FL3246 at 0x31, as
 * before. An AW21036 is ring= only: no board with one has been seen.
 */
static const char *find_ring(char *buf, size_t len)
{
	static const u16 order[] = { 0x31, 0x30, 0x32, 0x33 };
	struct device_node *bus;
	struct i2c_adapter *adap;
	const char *chip = "is31fl3246";
	u16 addr = 0x31;
	int i;

	bus = of_find_node_by_path(RING_BUS);
	adap = bus ? of_find_i2c_adapter_by_node(bus) : NULL;
	of_node_put(bus);
	if (!adap) {
		pr_warn("cannoli_hwfixup: " RING_BUS " has no adapter\n");
		goto out;
	}
	for (i = 0; i < ARRAY_SIZE(order); i++) {
		int c0 = ring_read(adap, order[i], LP5036_DEV_CFG0);
		int c1 = c0 < 0 ? c0 : ring_read(adap, order[i], LP5036_DEV_CFG1);
		int l1 = c1 < 0 ? c1 : ring_read(adap, order[i], LP5036_LED_CFG1);

		if (c0 >= 0)
			pr_info("cannoli_hwfixup: ring 0-%04x reads %02x %02x %02x\n", order[i], c0 & 0xff,
				c1 & 0xff, l1 & 0xff);
		if (ring_is_lp5036(c0, c1, l1)) {
			chip = "lp5036";
			addr = order[i];
			break;
		}
	}
	i2c_put_adapter(adap);
out:
	snprintf(buf, len, RING_BUS "/%s@%x", chip, addr);
	return buf;
}

static int __init cannoli_hwfixup_init(void)
{
	struct device_node *np[MAX_NODES], *first[MAX_NODES], *rn;
	char buf[64];
	const char *rp = NULL;
	int i, n = 0, want = 0, count = min(nnodes, MAX_NODES);
	bool have_ring = false;

	/* Every choice and relink before any device is made: each one made can start the card's probe. */
	for (i = 0; i < count; i++) {
		if (!strncmp(nodes[i], RING_BUS "/", strlen(RING_BUS "/")))
			have_ring = true;
		np[i] = choose(nodes[i], &first[i]);
		if (!np[i])
			pr_warn("cannoli_hwfixup: %s: no such node\n", nodes[i]);
		else if (first[i])
			relink(first[i], np[i]);
		of_node_put(first[i]);
	}
	for (i = 0; i < count; i++) {
		made[i] = np[i] ? bring_up(np[i]) : NULL;
		want++;
		if (made[i])
			n++;
	}
	if (!have_ring && strcmp(ring, "none"))
		rp = strcmp(ring, "auto") ? ring : find_ring(buf, sizeof(buf));
	if (rp) {
		rn = of_find_node_by_path(rp);
		if (!rn)
			pr_warn("cannoli_hwfixup: %s: no such node\n", rp);
		made[MAX_NODES] = rn ? bring_up(rn) : NULL;
		want++;
		if (made[MAX_NODES])
			n++;
	}
	pr_info("cannoli_hwfixup: %d of %d parts brought up\n", n, want);
	return 0;
}

static void __exit cannoli_hwfixup_exit(void)
{
	int i;

	for (i = MAX_NODES; i >= 0; i--) {
		if (!made[i])
			continue;
		of_node_clear_flag(made[i]->dev.of_node, OF_POPULATED);
		i2c_unregister_device(made[i]);
	}
}

module_init(cannoli_hwfixup_init);
module_exit(cannoli_hwfixup_exit);
MODULE_DESCRIPTION("Echo Dot 5th gen: the I2C parts U-Boot leaves disabled on a recovery boot");
MODULE_LICENSE("GPL");
