/* SPDX-License-Identifier: GPL-2.0 */
/*
 * What CIP's Bluetooth code calls and the Dot 3's 4.4.22 does not have yet, word for word from the same CIP
 * tree (lib/string_helpers.c, net/core/skbuff.c, include/linux/kref.h). build-bt-modules.sh puts it in
 * front of the three files that call them.
 */
#ifndef TECHO5_BT_COMPAT_H
#define TECHO5_BT_COMPAT_H

#include <linux/kref.h>
#include <linux/skbuff.h>
#include <linux/string.h>

static inline void memcpy_and_pad(void *dest, size_t dest_len, const void *src, size_t count,
				  int pad)
{
	if (dest_len > count) {
		memcpy(dest, src, count);
		memset(dest + count, pad,  dest_len - count);
	} else {
		memcpy(dest, src, dest_len);
	}
}

static inline void *skb_pull_data(struct sk_buff *skb, size_t len)
{
	void *data = skb->data;

	if (skb->len < len)
		return NULL;

	skb_pull(skb, len);

	return data;
}

static inline int kref_read(const struct kref *kref)
{
	return atomic_read(&kref->refcount);
}

#endif
