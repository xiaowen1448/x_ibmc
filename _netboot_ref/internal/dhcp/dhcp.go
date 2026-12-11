package dhcp

import (
	"context"
	"encoding/binary"
	"fmt"
	"net"
	"strconv"
	"strings"
	"time"

	"pxe/internal/observability"
	"pxe/internal/storage"
)

const magicCookie = "\x63\x82\x53\x63"

func Serve(ctx context.Context, settings storage.ServiceSettings, store *storage.Store, events *observability.Hub, conn net.PacketConn, proxy bool) error {
	addr := conn.LocalAddr().String()
	_, port, _ := net.SplitHostPort(addr)
	defer conn.Close()
	name := "DHCP"
	if proxy {
		name = "ProxyDHCP"
	}
	events.Publish("info", "dhcp", name+" 已启动: "+addr)
	stop := context.AfterFunc(ctx, func() { _ = conn.Close() })
	defer stop()
	buf := make([]byte, 1500)
	for {
		n, remote, err := conn.ReadFrom(buf)
		if err != nil {
			select {
			case <-ctx.Done():
				events.Publish("info", "dhcp", name+" 已停止")
				return nil
			default:
				return err
			}
		}
		req := append([]byte(nil), buf[:n]...)
		resp := buildResponse(ctx, settings, store, events, req, proxy)
		if len(resp) == 0 {
			continue
		}
		sendResponse(conn, remote, req, resp, name, port, proxy, events)
	}
}

func sendResponse(conn net.PacketConn, remote net.Addr, req, resp []byte, name, port string, proxy bool, events *observability.Hub) {
	// This server serves one local subnet; relayed requests are rejected in buildResponse.
	target := net.Addr(&net.UDPAddr{IP: net.IPv4bcast, Port: 68})
	if proxy && port == "4011" && validResponseAddr(remote) {
		target = remote
	} else if responseMessageType(resp) != 6 && len(req) >= 240 {
		if ip := net.IP(req[12:16]); !ip.IsUnspecified() {
			target = &net.UDPAddr{IP: ip, Port: 68}
		}
	}
	if _, err := conn.WriteTo(resp, target); err != nil {
		events.Publish("error", "dhcp", fmt.Sprintf("%s 响应发送失败: target=%s error=%s", name, target, err))
	}
}

func validResponseAddr(addr net.Addr) bool {
	udp, ok := addr.(*net.UDPAddr)
	if !ok {
		return addr != nil
	}
	return udp.IP != nil && !udp.IP.Equal(net.IPv4zero)
}

func responseMessageType(resp []byte) byte {
	if len(resp) < 240 {
		return 0
	}
	if v := parseOptions(resp[240:]); len(v[53]) > 0 {
		return v[53][0]
	}
	return 0
}

func buildResponse(ctx context.Context, settings storage.ServiceSettings, store *storage.Store, events *observability.Hub, req []byte, proxy bool) []byte {
	if len(req) < 240 || req[0] != 1 || req[1] != 1 || req[2] != 6 || string(req[236:240]) != magicCookie {
		return nil
	}
	if !net.IP(req[24:28]).IsUnspecified() {
		return nil
	}
	opts := parseOptions(req[240:])
	msgType := byte(0)
	if v := opts[53]; len(v) > 0 {
		msgType = v[0]
	}
	if msgType == 4 || msgType == 7 {
		if !proxy && settings.DHCP.Mode == "dhcp" && len(opts[54]) == 4 && net.IP(opts[54]).String() == settings.Server.AdvertiseIP {
			ip := net.IP(req[12:16]).String()
			if msgType == 4 && len(opts[50]) == 4 {
				ip = net.IP(opts[50]).String()
			}
			if err := store.ReleaseLease(ctx, macFromPacket(req), ip, msgType == 4); err != nil {
				events.Publish("error", "dhcp", err.Error())
			}
		}
		return nil
	}
	if msgType != 1 && msgType != 3 {
		return nil
	}
	if !proxy && msgType == 3 && len(opts[54]) == 4 && net.IP(opts[54]).String() != settings.Server.AdvertiseIP {
		return nil
	}
	mac := macFromPacket(req)
	vendorClass := string(opts[60])
	arch := archName(opts[93], vendorClass)
	userClass := string(opts[77])
	isIPXE := contains(opts[77], "iPXE") || contains(opts[60], "iPXE") || len(opts[175]) > 0
	isPXE := isPXEClient(opts, vendorClass, isIPXE)
	clientIP := net.IP(req[12:16]).String()
	if !isPXE && settings.DHCP.NonPXEAction == "ignore" {
		events.Publish("info", "dhcp", fmt.Sprintf("忽略普通 DHCP 客户端 %s: vendor=%q", mac, vendorClass))
		return nil
	}
	if !proxy && settings.DHCP.Mode == "dhcp" {
		requested := ""
		if len(opts[50]) == 4 {
			requested = net.IP(opts[50]).String()
		} else if clientIP != "0.0.0.0" {
			requested = clientIP
		}
		var err error
		clientIP, err = store.LeaseAddress(ctx, settings, mac, requested, msgType == 3)
		if err != nil {
			events.Publish("error", "dhcp", "租约处理失败: "+err.Error())
			return nil
		}
		if clientIP == "" {
			if msgType == 3 {
				return nak(req, settings, "请求地址不可用")
			}
			return nil
		}
	}

	if !isPXE {
		if proxy || settings.DHCP.Mode != "dhcp" {
			return nil
		}
		if err := store.UpsertClientSeen(ctx, mac, clientIP, "dhcp", "dhcp"); err != nil {
			events.Publish("error", "dhcp", "记录客户端失败: "+err.Error())
		}

		events.Publish("info", "dhcp", fmt.Sprintf("向普通 DHCP 客户端 %s 分配网络参数: ip=%s vendor=%q", mac, clientIP, vendorClass))
		return offerNetworkConfig(req, settings, clientIP)
	}
	status := "pxe"
	if isIPXE {
		status = "ipxe"
	}
	if err := store.UpsertClientSeen(ctx, mac, clientIP, arch, status); err != nil {
		events.Publish("error", "dhcp", "记录客户端失败: "+err.Error())
	}

	events.Publish("info", "dhcp", fmt.Sprintf("客户端 %s 请求启动信息: msg=%d arch=%s vendor=%q user=%q ipxe=%v proxy=%v", mac, msgType, arch, vendorClass, userClass, isIPXE, proxy))

	boot := executableBootFile(settings, arch)
	if isIPXE && !isNetbootXYZ(boot) {
		// Generic iPXE must not chainload itself. netboot.xyz needs the original
		// boot metadata after DHCP to enter its built-in local TFTP flow.
		if proxy || settings.DHCP.Mode != "dhcp" {
			return nil
		}
		return offerNetworkConfig(req, settings, clientIP)
	}
	events.Publish("info", "dhcp", fmt.Sprintf("向 %s 响应原始 PXE 可执行启动文件: %s", mac, boot))
	return offerBootFile(req, settings, clientIP, boot, pxeVendorOptions(settings), proxy)
}

// pxeVendorOptions builds the DHCP option 43 (vendor-encapsulated-options)
// payload according to dhcp.option43:
//
//	off       - send nothing. dnsmasq's proxy-DHCP default, and the only
//	            setting verified to work on Lenovo ThinkSystem UEFI PXE
//	            stacks (UNDI:003001).
//	mtftp     - sub-option 1 = PXE.mtftp-ip, length 4, value 0.0.0.0, the
//	            minimal encoding from ISC dhcpd's official PXE example. It
//	            tells the client "this server cannot provide multicast TFTP"
//	            so it falls back to unicast. ISC's comment is explicit that at
//	            least one PXE sub-option must be set for the client boot ROM
//	            to recognise the server as PXE-capable.
//	discovery - sub-option 6 = PXE_DISCOVERY_CONTROL, value 0x08, requires
//	            the client to use the PXE_BOOT_SERVERS list from sub-option 8.
//	            That list is not sent, so strict stacks discard the OFFER.
//
// The previous hard-coded value was "mtftp". Field testing against Lenovo
// ThinkSystem showed both the mtftp and discovery encodings make its strict
// UEFI PXE stack drop the OFFER and retry DISCOVER with exponential backoff,
// so the default is now "off" (matching dnsmasq and the Python engine).
// The boot server itself is advertised through siaddr plus the file field and
// options 66/67, which is what dnsmasq, ISC dhcpd and Windows DHCP+WDS all do.
func pxeVendorOptions(settings storage.ServiceSettings) []byte {
	switch strings.ToLower(strings.TrimSpace(settings.DHCP.Option43)) {
	case "mtftp":
		return []byte{1, 4, 0, 0, 0, 0, 255}
	case "discovery":
		return []byte{6, 1, 8, 255}
	default:
		return nil
	}
}

// Match only root-level filenames shipped by the firmware catalog. Renamed or
// custom binaries cannot safely be assumed to contain netboot.xyz's script.
func isNetbootXYZ(boot string) bool {
	switch boot {
	case "netboot.xyz.kpxe", "netboot.xyz-undionly.kpxe", "netboot.xyz.efi", "netboot.xyz-arm64.efi":
		return true
	default:
		return false
	}
}

func executableBootFile(settings storage.ServiceSettings, arch string) string {
	switch arch {
	case "uefi_ia32":
		return settings.BootFiles.UEFIIA32
	case "uefi_x64":
		return settings.BootFiles.UEFIX64
	case "uefi_arm32":
		return settings.BootFiles.UEFIARM32
	case "uefi_arm64":
		return settings.BootFiles.UEFIARM64
	case "bios":
		return settings.BootFiles.BIOS
	default:
		return ""
	}
}

func offerBootFile(req []byte, settings storage.ServiceSettings, yiaddr, bootFile string, opt43 []byte, proxy bool) []byte {
	return offerResponse(req, settings, yiaddr, bootFile, opt43, proxy, true)
}

func offerNetworkConfig(req []byte, settings storage.ServiceSettings, yiaddr string) []byte {
	return offerResponse(req, settings, yiaddr, "", nil, false, false)
}

func offerResponse(req []byte, settings storage.ServiceSettings, yiaddr, bootFile string, opt43 []byte, proxy, includePXE bool) []byte {
	serverIP := net.ParseIP(settings.Server.AdvertiseIP).To4()
	if serverIP == nil {
		return nil
	}
	nextServerIP := net.IPv4zero.To4()
	if includePXE {
		nextServerIP = serverIP
	}
	// ProxyDHCP supplies boot metadata, never an address lease.
	if proxy {
		yiaddr = "0.0.0.0"
	}
	yi := net.ParseIP(yiaddr).To4()
	if yi == nil {
		yi = net.IPv4zero
	}
	msgType := byte(2)
	opts := parseOptions(req[240:])
	if len(opts[53]) > 0 && opts[53][0] == 3 {
		msgType = 5
	}
	resp := make([]byte, 0, 548)
	resp = append(resp, 2, 1, 6, 0)
	resp = append(resp, req[4:8]...)
	resp = append(resp, 0, 0, req[10], req[11])
	resp = append(resp, req[12:16]...)
	resp = append(resp, yi...)
	resp = append(resp, nextServerIP...)
	resp = append(resp, req[24:28]...)
	resp = append(resp, req[28:44]...)
	resp = append(resp, make([]byte, 64)...)
	fileBytes := []byte(bootFile)
	if len(fileBytes) > 127 {
		fileBytes = fileBytes[:127]
	}
	resp = append(resp, fileBytes...)
	resp = append(resp, make([]byte, 128-len(fileBytes))...)
	resp = append(resp, []byte(magicCookie)...)
	resp = opt(resp, 53, []byte{msgType})
	resp = opt(resp, 54, serverIP)
	if includePXE {
		resp = opt(resp, 60, []byte("PXEClient"))
	}
	if v := opts[97]; len(v) > 0 {
		resp = opt(resp, 97, v)
	}
	if len(opt43) > 0 {
		resp = opt(resp, 43, opt43)
	}
	if bootFile != "" {
		resp = opt(resp, 66, []byte(nextServerIP.String()))
		resp = opt(resp, 67, append([]byte(bootFile), 0))
	}
	if settings.DHCP.Mode == "dhcp" && !proxy {
		if mask := net.ParseIP(settings.DHCP.SubnetMask).To4(); mask != nil {
			resp = opt(resp, 1, mask)
		}
		if router := net.ParseIP(settings.DHCP.Router).To4(); router != nil {
			resp = opt(resp, 3, router)
		}
		if len(settings.DHCP.DNS) > 0 {
			var dns []byte
			for _, item := range settings.DHCP.DNS {
				if ip := net.ParseIP(item).To4(); ip != nil {
					dns = append(dns, ip...)
				}
			}
			resp = opt(resp, 6, dns)
		}
		lease := make([]byte, 4)
		binary.BigEndian.PutUint32(lease, uint32(settings.DHCP.LeaseTimeSeconds))
		resp = opt(resp, 51, lease)
		renew := make([]byte, 4)
		binary.BigEndian.PutUint32(renew, uint32(settings.DHCP.LeaseTimeSeconds/2))
		resp = opt(resp, 58, renew)
		rebinding := make([]byte, 4)
		binary.BigEndian.PutUint32(rebinding, uint32(settings.DHCP.LeaseTimeSeconds*7/8))
		resp = opt(resp, 59, rebinding)
	}
	resp = append(resp, 255)
	return resp
}

func nak(req []byte, settings storage.ServiceSettings, message string) []byte {
	serverIP := net.ParseIP(settings.Server.AdvertiseIP).To4()
	if serverIP == nil {
		return nil
	}
	resp := make([]byte, 0, 548)
	resp = append(resp, 2, 1, 6, 0)
	resp = append(resp, req[4:8]...)
	resp = append(resp, 0, 0, req[10], req[11])
	resp = append(resp, req[12:16]...)
	resp = append(resp, make([]byte, 4)...)
	resp = append(resp, serverIP...)
	resp = append(resp, req[24:28]...)
	resp = append(resp, req[28:44]...)
	resp = append(resp, make([]byte, 64+128)...)
	resp = append(resp, []byte(magicCookie)...)
	resp = opt(resp, 53, []byte{6})
	resp = opt(resp, 54, serverIP)
	resp = opt(resp, 56, []byte(message))
	resp = append(resp, 255)
	return resp
}

func parseOptions(raw []byte) map[byte][]byte {
	out := map[byte][]byte{}
	for i := 0; i < len(raw); {
		code := raw[i]
		i++
		if code == 0 {
			continue
		}
		if code == 255 || i >= len(raw) {
			break
		}
		ln := int(raw[i])
		i++
		if i+ln > len(raw) {
			break
		}
		out[code] = raw[i : i+ln]
		i += ln
	}
	return out
}

func opt(pkt []byte, code byte, val []byte) []byte {
	if len(val) == 0 {
		return pkt
	}
	if len(val) > 255 {
		val = val[:255]
	}
	pkt = append(pkt, code, byte(len(val)))
	pkt = append(pkt, val...)
	return pkt
}

func macFromPacket(pkt []byte) string {
	return storage.NormalizeMAC(net.HardwareAddr(pkt[28:34]).String())
}

// archCodeNames maps DHCP option 93 (client system architecture) values to
// the internal firmware keys. Values follow the IANA "Processor Architecture"
// registry: 0 = x86 BIOS, 6 = EFI IA32, 7/9 = EFI x64, 10/11 = EFI ARM.
//
// Anything else (1 PC-98, 2 EFI Itanium, 3 Alpha, 4 Arc, 5 lean client,
// 8 EFI Xscale, 12+ RISC-V/LoongArch/MIPS) is deliberately NOT treated as
// BIOS: modern Lenovo/Inspur/xFusion servers are UEFI-only, and handing them
// the legacy undionly.kpxe leaves the machine stuck with no boot file at all.
const defaultArch = "uefi_x64"

var archCodeNames = map[uint16]string{
	0:  "bios",
	6:  "uefi_ia32",
	7:  "uefi_x64",
	9:  "uefi_x64",
	10: "uefi_arm32",
	11: "uefi_arm64",
}

// vendorClassArch reads the architecture out of the option 60 vendor class,
// e.g. "PXEClient:Arch:00007:UNDI:003001". Some firmware (Inspur and xFusion
// UEFI stacks in particular) sends the arch only here and omits option 93, so
// reading option 93 alone misclassifies them as BIOS. The fields are separate
// colon-delimited tokens, not "Arch:00007" as a single token.
func vendorClassArch(vendorClass string) (uint16, bool) {
	parts := strings.Split(vendorClass, ":")
	for i, part := range parts {
		if !strings.EqualFold(strings.TrimSpace(part), "arch") || i+1 >= len(parts) {
			continue
		}
		digits := strings.TrimSpace(parts[i+1])
		code, err := strconv.ParseUint(digits, 10, 16)
		if err != nil {
			continue
		}
		return uint16(code), true
	}
	return 0, false
}

func archName(v []byte, vendorClass string) string {
	if len(v) >= 2 {
		code := binary.BigEndian.Uint16(v[:2])
		if name, ok := archCodeNames[code]; ok {
			return name
		}
	}
	if code, ok := vendorClassArch(vendorClass); ok {
		if name, ok := archCodeNames[code]; ok {
			return name
		}
	}
	return defaultArch
}

func isPXEClient(opts map[byte][]byte, vendorClass string, isIPXE bool) bool {
	if isIPXE {
		return true
	}
	// Option 60 spelling varies in the wild ("PXEClient", "PXECLIENT").
	if len(vendorClass) > 0 && strings.Contains(strings.ToLower(vendorClass), "pxeclient") {
		return true
	}
	// Option 93 (client-arch) and option 94 (client network interface
	// identifier, RFC 4578) are only sent by PXE boot ROMs. Some Inspur,
	// xFusion and older Lenovo/IBM stacks omit option 60 entirely, and in
	// proxy mode those clients would otherwise be ignored outright.
	return len(opts[93]) >= 2 || len(opts[94]) > 0
}

func contains(v []byte, needle string) bool {
	return len(v) > 0 && stringContains(string(v), needle)
}

func stringContains(s, needle string) bool {
	for i := 0; i+len(needle) <= len(s); i++ {
		if s[i:i+len(needle)] == needle {
			return true
		}
	}
	return false
}

func DetectServers(ctx context.Context, listenIP string, timeout time.Duration, excludeIPs ...string) ([]string, error) {
	if listenIP == "" || listenIP == "0.0.0.0" {
		listenIP = "0.0.0.0"
	}
	excluded := excludedIPs(excludeIPs)
	addr, err := net.ResolveUDPAddr("udp4", net.JoinHostPort(listenIP, "68"))
	if err != nil {
		return nil, err
	}
	conn, err := net.ListenUDP("udp4", addr)
	if err != nil {
		return nil, err
	}
	defer conn.Close()
	xid := []byte{0x50, 0x58, 0x45, 0x01}
	pkt := dhcpDiscoverPacket(xid)
	dst, _ := net.ResolveUDPAddr("udp4", "255.255.255.255:67")
	_, _ = conn.WriteToUDP(pkt, dst)
	found := readDHCPServers(ctx, conn, timeout, xid, excluded)
	return keys(found), nil
}

type InterfaceProbe struct {
	Interface string   `json:"interface"`
	IP        string   `json:"ip"`
	Broadcast string   `json:"broadcast"`
	Servers   []string `json:"servers"`
	Error     string   `json:"error,omitempty"`
}

func DetectServersByInterface(ctx context.Context, listenIP string, timeout time.Duration, excludeIPs ...string) ([]InterfaceProbe, error) {
	targets, err := dhcpProbeTargets(listenIP)
	if err != nil {
		return nil, err
	}
	excluded := excludedIPs(excludeIPs)
	results := make([]InterfaceProbe, 0, len(targets))
	for i, target := range targets {
		xid := []byte{0x50, 0x58, 0x45, byte(i + 1)}
		item := InterfaceProbe{Interface: target.name, IP: target.ip.String(), Broadcast: target.broadcast.String(), Servers: []string{}}
		servers, err := detectServersOnIP(ctx, target.ip.String(), target.broadcast.String(), timeout, xid, excluded)
		if err != nil {
			item.Error = err.Error()
		} else {
			item.Servers = keys(servers)
		}
		results = append(results, item)
	}
	return results, nil
}

type dhcpProbeTarget struct {
	name      string
	ip        net.IP
	broadcast net.IP
}

func dhcpProbeTargets(listenIP string) ([]dhcpProbeTarget, error) {
	filterIP := net.ParseIP(listenIP).To4()
	if listenIP == "" || listenIP == "0.0.0.0" {
		filterIP = nil
	}
	ifaces, err := net.Interfaces()
	if err != nil {
		return nil, err
	}
	var targets []dhcpProbeTarget
	for _, iface := range ifaces {
		if iface.Flags&net.FlagUp == 0 || iface.Flags&net.FlagLoopback != 0 {
			continue
		}
		addrs, _ := iface.Addrs()
		for _, addr := range addrs {
			ip, ipNet, err := net.ParseCIDR(addr.String())
			if err != nil || ip.To4() == nil || ipNet == nil {
				continue
			}
			ip = ip.To4()
			if filterIP != nil && !ip.Equal(filterIP) {
				continue
			}
			targets = append(targets, dhcpProbeTarget{name: iface.Name, ip: ip, broadcast: probeBroadcast(ip, ipNet.Mask)})
		}
	}
	return targets, nil
}

func detectServersOnIP(ctx context.Context, listenIP, broadcast string, timeout time.Duration, xid []byte, excluded map[string]bool) (map[string]bool, error) {
	addr, err := net.ResolveUDPAddr("udp4", net.JoinHostPort(listenIP, "68"))
	if err != nil {
		return nil, err
	}
	conn, err := net.ListenUDP("udp4", addr)
	if err != nil {
		return nil, err
	}
	defer conn.Close()
	pkt := dhcpDiscoverPacket(xid)
	if dst, err := net.ResolveUDPAddr("udp4", net.JoinHostPort(broadcast, "67")); err == nil {
		_, _ = conn.WriteToUDP(pkt, dst)
	}
	if dst, err := net.ResolveUDPAddr("udp4", "255.255.255.255:67"); err == nil {
		_, _ = conn.WriteToUDP(pkt, dst)
	}
	return readDHCPServers(ctx, conn, timeout, xid, excluded), nil
}

func dhcpDiscoverPacket(xid []byte) []byte {
	pkt := make([]byte, 0, 300)
	pkt = append(pkt, 1, 1, 6, 0)
	pkt = append(pkt, xid...)
	pkt = append(pkt, 0, 0, 0x80, 0)
	pkt = append(pkt, make([]byte, 16)...)
	pkt = append(pkt, []byte{0, 17, 34, 51, 68, 85}...)
	pkt = append(pkt, make([]byte, 10+64+128)...)
	pkt = append(pkt, []byte(magicCookie)...)
	pkt = opt(pkt, 53, []byte{1})
	pkt = opt(pkt, 55, []byte{1, 3, 6, 12, 15, 54})
	pkt = append(pkt, 255)
	return pkt
}

func readDHCPServers(ctx context.Context, conn *net.UDPConn, timeout time.Duration, xid []byte, excluded map[string]bool) map[string]bool {
	deadline := time.Now().Add(timeout)
	found := map[string]bool{}
	buf := make([]byte, 1500)
	for time.Now().Before(deadline) {
		select {
		case <-ctx.Done():
			return found
		default:
		}
		_ = conn.SetReadDeadline(time.Now().Add(500 * time.Millisecond))
		n, _, err := conn.ReadFromUDP(buf)
		if err != nil || n < 240 {
			continue
		}
		if len(xid) == 4 && string(buf[4:8]) != string(xid) {
			continue
		}
		opts := parseOptions(buf[240:n])
		if v := opts[53]; len(v) > 0 && v[0] == 2 {
			if sid := opts[54]; len(sid) == 4 {
				ip := net.IP(sid).String()
				if !excluded[ip] {
					found[ip] = true
				}
			}
		}
	}
	return found
}

func excludedIPs(excludeIPs []string) map[string]bool {
	excluded := map[string]bool{}
	for _, ip := range excludeIPs {
		if parsed := net.ParseIP(ip).To4(); parsed != nil {
			excluded[parsed.String()] = true
		}
	}
	return excluded
}

func probeBroadcast(ip net.IP, mask net.IPMask) net.IP {
	ip = ip.To4()
	out := make(net.IP, 4)
	for i := 0; i < 4; i++ {
		out[i] = ip[i] | ^mask[i]
	}
	return out
}

func keys(m map[string]bool) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	return out
}
