// ubiblock puts a read-only block device over a UBI volume, or takes it away, as mtd-utils' ubiblock
// does: the Echo Dot 5th gen's boot script mounts Fire OS's system_a (SquashFS on UBI) through one to
// adopt the unit's own speaker tuning, and busybox has no tool for it. The kernel creates
// /dev/ubiblockD_N for /dev/ubiD_N.
//
// It also rewrites a whole volume from a file, as mtd-utils' ubiupdatevol does, since TECHO5 carries no
// other UBI tool: tools/cannoli-boot-default.py writes slot A's U-Boot with it from TECHO5, which is the
// way back to Fire OS by default on a unit whose Volume-Up does not work.
//
//	ubiblock create /dev/ubi0_9
//	ubiblock remove /dev/ubi0_9
//	ubiblock update /dev/ubi0_0 uboot_a.img
package main

import (
	"fmt"
	"os"
	"syscall"
	"unsafe"
)

// The volume ioctls of include/uapi/mtd/ubi-user.h: UBI_IOCVOLCRBLK is _IOW('O', 7, struct
// ubi_blkcreate_req), a struct of 128 padding bytes, UBI_IOCVOLRMBLK is _IO('O', 8), and UBI_IOCVOLUP
// is _IOW('O', 0, __s64), the volume's new length, after which exactly that many bytes are written.
const (
	iocVolCreateBlock = 1<<30 | 128<<16 | 'O'<<8 | 7
	iocVolRemoveBlock = 'O'<<8 | 8
	iocVolUpdate      = 1<<30 | 8<<16 | 'O'<<8 | 0
)

func main() {
	block := len(os.Args) == 3 && (os.Args[1] == "create" || os.Args[1] == "remove")
	if !block && !(len(os.Args) == 4 && os.Args[1] == "update") {
		fmt.Fprintln(os.Stderr, "usage: ubiblock create|remove /dev/ubiD_N, or ubiblock update /dev/ubiD_N <image>")
		os.Exit(2)
	}
	if os.Args[1] == "update" {
		if err := update(os.Args[2], os.Args[3]); err != nil {
			fmt.Fprintln(os.Stderr, "ubiblock: update:", err)
			os.Exit(1)
		}
		return
	}
	f, err := os.OpenFile(os.Args[2], os.O_RDONLY, 0)
	if err != nil {
		fmt.Fprintln(os.Stderr, "ubiblock:", err)
		os.Exit(1)
	}
	defer f.Close()

	var req [128]byte
	cmd, arg := uintptr(iocVolRemoveBlock), uintptr(0)
	if os.Args[1] == "create" {
		cmd, arg = iocVolCreateBlock, uintptr(unsafe.Pointer(&req))
	}
	_, _, errno := syscall.Syscall(syscall.SYS_IOCTL, f.Fd(), cmd, arg)
	switch {
	case errno == 0:
	case errno == syscall.EEXIST && os.Args[1] == "create":
		// Already there, from a boot that stopped before it took it away: use it.
	default:
		fmt.Fprintf(os.Stderr, "ubiblock: %s %s: %v\n", os.Args[1], os.Args[2], errno)
		os.Exit(1)
	}
}

// update replaces the volume's contents with the image, read whole first so that nothing short of the
// write itself can stop it halfway: UBI marks the volume corrupted from the ioctl until the last byte.
func update(volume, image string) error {
	data, err := os.ReadFile(image)
	if err != nil {
		return err
	}
	f, err := os.OpenFile(volume, os.O_RDWR, 0)
	if err != nil {
		return err
	}
	defer f.Close()
	length := int64(len(data))
	if _, _, errno := syscall.Syscall(syscall.SYS_IOCTL, f.Fd(), iocVolUpdate, uintptr(unsafe.Pointer(&length))); errno != 0 {
		return fmt.Errorf("%s: %v", volume, errno)
	}
	for len(data) > 0 {
		n, err := f.Write(data)
		if err != nil {
			return fmt.Errorf("%s: %v", volume, err)
		}
		data = data[n:]
	}
	return f.Close()
}
