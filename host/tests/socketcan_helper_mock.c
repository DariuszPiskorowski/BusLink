/* Exercise the full helper with a fake rtnetlink peer. */
#define main helper_main
#include "../linux/buslink-can-config.c"
#undef main
#include <assert.h>

static struct request last;
static struct can_link original, current;
static const char *scenario;
static bool fd_mode, virtual_link, restoring, failed;
static unsigned int sequence, writes;
static int response_error;

int __wrap_socket(int domain, int type, int protocol)
{
    assert(domain == AF_NETLINK && type == (SOCK_RAW | SOCK_CLOEXEC));
    assert(protocol == NETLINK_ROUTE);
    return 100;
}

int __wrap_setsockopt(int fd, int level, int name, const void *value, socklen_t size)
{
    assert(fd == 100 && level == SOL_SOCKET && name == SO_RCVTIMEO);
    assert(value && size == sizeof(struct timeval));
    return 0;
}

static void apply_request(void)
{
    if (last.link.ifi_change) {
        assert(last.link.ifi_change == IFF_UP);
        current.up = !!(last.link.ifi_flags & IFF_UP);
        return;
    }
    assert(!current.up);
    struct rtattr *info = find_attribute(IFLA_RTA(&last.link), IFLA_PAYLOAD(&last.header),
                                         IFLA_LINKINFO);
    assert(info);
    struct rtattr *settings = find_attribute(RTA_DATA(info), RTA_PAYLOAD(info), IFLA_INFO_DATA);
    assert(settings);
    struct can_bittiming nominal = {0}, data = {0};
    struct can_ctrlmode mode;
    assert(read_attribute(settings, IFLA_CAN_BITTIMING, &nominal, sizeof(nominal)));
    assert(read_attribute(settings, IFLA_CAN_CTRLMODE, &mode, sizeof(mode)));
    bool has_data = read_attribute(settings, IFLA_CAN_DATA_BITTIMING, &data, sizeof(data));
    if (restoring) {
        assert(has_data == !!(original.settings.mode & CAN_CTRLMODE_FD));
        assert(mode.flags == original.settings.mode);
        struct can_bittiming expected = original.settings.nominal;
        expected.bitrate = 0;
        assert(memcmp(&nominal, &expected, sizeof(nominal)) == 0);
        if (has_data) {
            expected = original.settings.data;
            expected.bitrate = 0;
            assert(memcmp(&data, &expected, sizeof(data)) == 0);
            struct rtattr *tdc = find_attribute(RTA_DATA(settings), RTA_PAYLOAD(settings),
                                                IFLA_CAN_TDC);
            uint32_t tdco;
            assert(tdc && read_attribute(tdc, IFLA_CAN_TDC_TDCO, &tdco, sizeof(tdco)));
            assert(tdco == original.settings.tdc[1]);
        }
        if (strcmp(scenario, "rollback-fail") == 0)
            response_error = -EIO;
        else
            current.settings = original.settings;
        return;
    }
    if (strcmp(scenario, "tsg3") == 0) {
        assert(has_data && mode.flags == CAN_CTRLMODE_FD);
        assert(!nominal.bitrate && nominal.tq == 125 && nominal.sjw == 3);
        assert(!data.bitrate && data.tq == 50 && data.sjw == 12);
        nominal.bitrate = data.bitrate = 500000;
        current.settings = (struct can_settings){.nominal = nominal, .data = data, .mode = mode.flags};
        return;
    }
    assert(nominal.bitrate == 250000);
    assert(mode.mask == CAN_CTRLMODE_FD);
    assert(mode.flags == (fd_mode ? CAN_CTRLMODE_FD : 0));
    assert(has_data == fd_mode);
    if (has_data)
        assert(data.bitrate == 2000000);
    current.settings = (struct can_settings){.nominal = nominal, .data = data, .mode = mode.flags};

    if (!strncmp(scenario, "rollback-", 9)) {
        /* Model a partial kernel update before the negative ACK. */
        response_error = -EINVAL;
        restoring = true;
        failed = true;
    } else if (strcmp(scenario, "rounding") == 0) {
        current.settings.nominal.bitrate = 249999;
        restoring = true;
        failed = true;
    }
}

ssize_t __wrap_sendto(int fd, const void *buffer, size_t length, int flags,
                      const struct sockaddr *address, socklen_t size)
{
    assert(fd == 100 && !flags && size == sizeof(struct sockaddr_nl));
    assert(((const struct sockaddr_nl *)address)->nl_pid == 0);
    assert(length <= sizeof(last));
    memcpy(&last, buffer, length);
    assert(last.header.nlmsg_len == length && last.header.nlmsg_seq == ++sequence);
    response_error = 0;
    if (last.header.nlmsg_type == RTM_GETLINK) {
        struct rtattr *name = find_attribute(IFLA_RTA(&last.link), IFLA_PAYLOAD(&last.header),
                                             IFLA_IFNAME);
        assert(name && strcmp(RTA_DATA(name), "can1") == 0);
    } else {
        assert(!virtual_link && last.header.nlmsg_type == RTM_NEWLINK);
        assert(last.header.nlmsg_flags & NLM_F_ACK);
        assert(last.link.ifi_index == current.index);
        ++writes;
        apply_request();
    }
    return length;
}

ssize_t __wrap_recvfrom(int fd, void *buffer, size_t size, int flags,
                        struct sockaddr *address, socklen_t *address_size)
{
    assert(fd == 100 && flags == MSG_TRUNC && *address_size == sizeof(struct sockaddr_nl));
    *(struct sockaddr_nl *)address = (struct sockaddr_nl){.nl_family = AF_NETLINK};
    if (last.header.nlmsg_type == RTM_GETLINK) {
        struct request reply = request(RTM_NEWLINK, current.index);
        reply.link.ifi_type = ARPHRD_CAN;
        reply.link.ifi_flags = current.up ? IFF_UP : 0;
        reply.header.nlmsg_seq = sequence;
        struct rtattr *info = attribute(&reply, IFLA_LINKINFO, NULL, 0);
        const char *kind = virtual_link ? "vcan" : "can";
        attribute(&reply, IFLA_INFO_KIND, kind, strlen(kind) + 1);
        struct rtattr *settings = attribute(&reply, IFLA_INFO_DATA, NULL, 0);
        const struct can_settings *cfg = &current.settings;
        const struct can_ctrlmode mode = {.flags = cfg->mode};
        attribute(&reply, IFLA_CAN_CTRLMODE, &mode, sizeof(mode));
        attribute(&reply, IFLA_CAN_BITTIMING, &cfg->nominal, sizeof(cfg->nominal));
        if (cfg->data.bitrate)
            attribute(&reply, IFLA_CAN_DATA_BITTIMING, &cfg->data, sizeof(cfg->data));
        if (cfg->tdc_present) {
            struct rtattr *tdc = attribute(&reply, IFLA_CAN_TDC, NULL, 0);
            attribute(&reply, IFLA_CAN_TDC_TDCO, &cfg->tdc[1], sizeof(cfg->tdc[1]));
            end_nested(&reply, tdc);
        }
        end_nested(&reply, settings);
        end_nested(&reply, info);
        assert(size >= reply.header.nlmsg_len);
        memcpy(buffer, &reply, reply.header.nlmsg_len);
        return reply.header.nlmsg_len;
    }
    struct {
        struct nlmsghdr header;
        struct nlmsgerr error;
    } reply = {
        .header = {.nlmsg_len = NLMSG_LENGTH(sizeof(struct nlmsgerr)),
                   .nlmsg_type = NLMSG_ERROR, .nlmsg_seq = sequence},
        .error = {.error = response_error},
    };
    assert(size >= sizeof(reply));
    memcpy(buffer, &reply, sizeof(reply));
    return sizeof(reply);
}

static void verify_result(void)
{
    if (virtual_link) {
        assert(writes == 0);
    } else if (strcmp(scenario, "tsg3") == 0) {
        assert(current.up && writes == 3 && current.settings.data.sjw == 12);
    } else if (failed) {
        if (strcmp(scenario, "rollback-fail") == 0) {
            assert(!current.up && !same_settings(&original.settings, &current.settings));
        } else {
            assert(current.up == original.up);
            assert(same_settings(&original.settings, &current.settings));
        }
    } else {
        assert(current.up && current.settings.nominal.bitrate == 250000);
        if (strcmp(scenario, "match") == 0)
            assert(writes == 0);
        else if (strcmp(scenario, "match-down") == 0)
            assert(writes == 1);
        else
            assert(writes == (original.up ? 3U : 2U));
    }
}

int main(int argc, char **argv)
{
    if (argc != 2)
        return helper_main(argc, argv);
    scenario = argv[1];
    fd_mode = strcmp(scenario, "fd") == 0 || strcmp(scenario, "rollback-up") == 0;
    virtual_link = strcmp(scenario, "virtual") == 0;
    original = (struct can_link){
        .index = 13,
        .up = strstr(scenario, "down") == NULL,
        .settings.nominal = {
            .bitrate = strncmp(scenario, "match", 5) == 0 ? 250000 : 500000,
            .tq = 100, .prop_seg = 5, .phase_seg1 = 10, .phase_seg2 = 4, .sjw = 2,
        },
    };
    if (strcmp(scenario, "rollback-down") == 0) {
        original.settings.mode = CAN_CTRLMODE_FD | CAN_CTRLMODE_TDC_AUTO;
        original.settings.data = (struct can_bittiming){.bitrate = 1000000, .tq = 50};
        original.settings.tdc_present = 2;
        original.settings.tdc[1] = 9;
    }
    if (strcmp(scenario, "tsg3") == 0) {
        original.settings.mode = CAN_CTRLMODE_FD;
        original.settings.data.bitrate = 500000;
    }
    current = original;
    assert(atexit(verify_result) == 0);
    if (strcmp(scenario, "tsg3") == 0) {
        char *timing[] = {argv[0], "can1", "fd", "500000", "500000", "125", "6", "6", "3",
                          "3", "50", "13", "14", "12", "12", NULL};
        return helper_main(15, timing);
    }
    char *args[] = {argv[0], "can1", fd_mode ? "fd" : "classic", "250000", "2000000", NULL};
    return helper_main(fd_mode ? 5 : 4, args);
}
