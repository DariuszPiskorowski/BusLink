/* Privileged SocketCAN configuration helper. Uses only rtnetlink. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/if_arp.h>
#include <linux/can/netlink.h>
#include <linux/rtnetlink.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

struct request {
    struct nlmsghdr header;
    struct ifinfomsg link;
    unsigned char attributes[256];
};

static void fail(const char *operation)
{
    perror(operation);
    exit(EXIT_FAILURE);
}

static struct rtattr *attribute(struct request *req, unsigned short type,
                                const void *value, size_t size)
{
    size_t offset = NLMSG_ALIGN(req->header.nlmsg_len);
    size_t end = offset + RTA_ALIGN(RTA_LENGTH(size));
    if (end > sizeof(*req)) {
        errno = EMSGSIZE;
        fail("building CAN netlink request");
    }
    struct rtattr *attr = (void *)((unsigned char *)req + offset);
    attr->rta_type = type;
    attr->rta_len = RTA_LENGTH(size);
    if (size)
        memcpy(RTA_DATA(attr), value, size);
    req->header.nlmsg_len = end;
    return attr;
}

static void end_nested(struct request *req, struct rtattr *attr)
{
    attr->rta_len = (unsigned char *)req + req->header.nlmsg_len - (unsigned char *)attr;
}

static struct request request(unsigned short type, int index)
{
    return (struct request){
        .header = {
            .nlmsg_len = NLMSG_LENGTH(sizeof(struct ifinfomsg)),
            .nlmsg_type = type,
            .nlmsg_flags = NLM_F_REQUEST | (type == RTM_NEWLINK ? NLM_F_ACK : 0),
        },
        .link = {.ifi_family = AF_UNSPEC, .ifi_index = index},
    };
}

/* One outstanding request at a time. Accept replies only from the kernel. */
static struct nlmsghdr *exchange(int fd, struct request *req, void *buffer, size_t size)
{
    static unsigned int sequence;
    req->header.nlmsg_seq = ++sequence;
    const struct sockaddr_nl kernel = {.nl_family = AF_NETLINK};
    if (sendto(fd, req, req->header.nlmsg_len, 0,
               (const struct sockaddr *)&kernel, sizeof(kernel)) < 0)
        return NULL;

    struct nlmsghdr *reply = buffer;
    do {
        struct sockaddr_nl sender = {0};
        socklen_t address_size = sizeof(sender);
        ssize_t length = recvfrom(fd, buffer, size, MSG_TRUNC,
                                  (struct sockaddr *)&sender, &address_size);
        if (length < 0)
            return NULL;
        if (sender.nl_family != AF_NETLINK || sender.nl_pid != 0 ||
            (size_t)length > size || !NLMSG_OK(reply, length)) {
            errno = EPROTO;
            return NULL;
        }
        /* An ACK for a timed-out operation may arrive during rollback. */
    } while (reply->nlmsg_seq < sequence);
    if (reply->nlmsg_seq != sequence) {
        errno = EPROTO;
        return NULL;
    }
    if (reply->nlmsg_type == NLMSG_ERROR) {
        if (NLMSG_PAYLOAD(reply, 0) < sizeof(struct nlmsgerr)) {
            errno = EPROTO;
            return NULL;
        }
        const struct nlmsgerr *error = NLMSG_DATA(reply);
        if (error->error) {
            errno = -error->error;
            return NULL;
        }
    }
    return reply;
}

static struct rtattr *find_attribute(struct rtattr *attr, int length, unsigned short type)
{
    for (; RTA_OK(attr, length); attr = RTA_NEXT(attr, length))
        if ((attr->rta_type & NLA_TYPE_MASK) == type)
            return attr;
    return NULL;
}

#define TDC_MODES (CAN_CTRLMODE_TDC_AUTO | CAN_CTRLMODE_TDC_MANUAL)

static const unsigned short tdc_types[] = {
    IFLA_CAN_TDC_TDCV, IFLA_CAN_TDC_TDCO, IFLA_CAN_TDC_TDCF,
};

struct can_settings {
    struct can_bittiming nominal;
    struct can_bittiming data;
    uint32_t mode;
    uint32_t tdc[3];
    unsigned int tdc_present;
};

struct can_link {
    int index;
    bool up;
    struct can_settings settings;
};

static bool read_attribute(struct rtattr *parent, unsigned short type, void *value, size_t size)
{
    struct rtattr *attr = find_attribute(RTA_DATA(parent), RTA_PAYLOAD(parent), type);
    if (!attr || RTA_PAYLOAD(attr) != size)
        return false;
    memcpy(value, RTA_DATA(attr), size);
    return true;
}

static int get_can_link(int fd, const char *channel, struct can_link *result)
{
    struct request req = request(RTM_GETLINK, 0);
    attribute(&req, IFLA_IFNAME, channel, strlen(channel) + 1);
    _Alignas(struct nlmsghdr) unsigned char buffer[8192];
    struct nlmsghdr *reply = exchange(fd, &req, buffer, sizeof(buffer));
    if (!reply)
        return -1;
    if (reply->nlmsg_type != RTM_NEWLINK || NLMSG_PAYLOAD(reply, 0) < sizeof(struct ifinfomsg)) {
        errno = EPROTO;
        return -1;
    }
    struct ifinfomsg *link = NLMSG_DATA(reply);
    struct rtattr *info = find_attribute(IFLA_RTA(link), IFLA_PAYLOAD(reply), IFLA_LINKINFO);
    char kind[sizeof("can")];
    if (link->ifi_type != ARPHRD_CAN || link->ifi_index <= 0 ||
        !info || !read_attribute(info, IFLA_INFO_KIND, kind, sizeof(kind)) ||
        memcmp(kind, "can", sizeof(kind)) != 0) {
        errno = ENODEV;
        return -1;
    }
    struct rtattr *data = find_attribute(RTA_DATA(info), RTA_PAYLOAD(info), IFLA_INFO_DATA);
    struct can_ctrlmode mode;
    if (!data || !read_attribute(data, IFLA_CAN_CTRLMODE, &mode, sizeof(mode))) {
        errno = EPROTO;
        return -1;
    }
    *result = (struct can_link){.index = link->ifi_index, .up = !!(link->ifi_flags & IFF_UP)};
    struct can_settings *settings = &result->settings;
    settings->mode = mode.flags;
    read_attribute(data, IFLA_CAN_BITTIMING, &settings->nominal, sizeof(settings->nominal));
    read_attribute(data, IFLA_CAN_DATA_BITTIMING, &settings->data, sizeof(settings->data));
    struct rtattr *tdc = find_attribute(RTA_DATA(data), RTA_PAYLOAD(data), IFLA_CAN_TDC);
    if (tdc && (mode.flags & TDC_MODES)) {
        /* In automatic mode TDCV is a measurement, not a setting. */
        size_t first = (mode.flags & CAN_CTRLMODE_TDC_MANUAL) ? 0 : 1;
        for (size_t i = first; i < sizeof(tdc_types) / sizeof(tdc_types[0]); ++i) {
            if (read_attribute(tdc, tdc_types[i], &settings->tdc[i], sizeof(settings->tdc[i])))
                settings->tdc_present |= 1U << i;
        }
    }
    return 0;
}

static int change_link(int fd, struct request *req)
{
    _Alignas(struct nlmsghdr) unsigned char buffer[8192];
    struct nlmsghdr *reply = exchange(fd, req, buffer, sizeof(buffer));
    if (!reply)
        return -1;
    if (reply->nlmsg_type != NLMSG_ERROR) {
        errno = EPROTO;
        return -1;
    }
    return 0;
}

static int set_up(int fd, int index, bool up)
{
    struct request req = request(RTM_NEWLINK, index);
    req.link.ifi_change = IFF_UP;
    req.link.ifi_flags = up ? IFF_UP : 0;
    return change_link(fd, &req);
}

static void add_bittiming(struct request *req, unsigned short type, struct can_bittiming timing)
{
    if (!timing.bitrate)
        return;
    /* The kernel accepts either a bitrate or explicit time quanta and segments. */
    if (timing.tq)
        timing.bitrate = 0;
    attribute(req, type, &timing, sizeof(timing));
}

static int set_timing(int fd, int index, const struct can_settings *config, uint32_t mask)
{
    struct request req = request(RTM_NEWLINK, index);
    struct rtattr *info = attribute(&req, IFLA_LINKINFO, NULL, 0);
    attribute(&req, IFLA_INFO_KIND, "can", sizeof("can"));
    struct rtattr *settings = attribute(&req, IFLA_INFO_DATA, NULL, 0);
    const struct can_ctrlmode mode = {.mask = mask, .flags = config->mode & mask};
    add_bittiming(&req, IFLA_CAN_BITTIMING, config->nominal);
    attribute(&req, IFLA_CAN_CTRLMODE, &mode, sizeof(mode));
    if (mode.flags & CAN_CTRLMODE_FD)
        add_bittiming(&req, IFLA_CAN_DATA_BITTIMING, config->data);
    if (config->tdc_present) {
        struct rtattr *tdc = attribute(&req, IFLA_CAN_TDC, NULL, 0);
        for (size_t i = 0; i < sizeof(tdc_types) / sizeof(tdc_types[0]); ++i) {
            if (config->tdc_present & (1U << i))
                attribute(&req, tdc_types[i], &config->tdc[i], sizeof(config->tdc[i]));
        }
        end_nested(&req, tdc);
    }
    end_nested(&req, settings);
    end_nested(&req, info);
    return change_link(fd, &req);
}

static bool same_settings(const struct can_settings *a, const struct can_settings *b)
{
    return a->mode == b->mode && a->tdc_present == b->tdc_present &&
           memcmp(&a->nominal, &b->nominal, sizeof(a->nominal)) == 0 &&
           memcmp(&a->data, &b->data, sizeof(a->data)) == 0 &&
           memcmp(a->tdc, b->tdc, sizeof(a->tdc)) == 0;
}

static int read_same_link(int fd, const char *channel, int index, struct can_link *link)
{
    if (get_can_link(fd, channel, link) < 0)
        return -1;
    if (link->index != index) {
        errno = ENODEV;
        return -1;
    }
    return 0;
}

static const char *restore_link(int fd, const char *channel, const struct can_link *saved)
{
    struct can_link current;
    if (read_same_link(fd, channel, saved->index, &current) < 0)
        return "reading interface before restore";

    bool changed = !same_settings(&current.settings, &saved->settings);
    if (changed || (!current.up && saved->settings.nominal.bitrate)) {
        if (current.up && set_up(fd, current.index, false) < 0)
            return "stopping interface for restore";
        if (set_timing(fd, saved->index, &saved->settings,
                       CAN_CTRLMODE_FD | CAN_CTRLMODE_FD_NON_ISO | TDC_MODES |
                       saved->settings.mode) < 0)
            return "restoring CAN timing and mode";
        if (read_same_link(fd, channel, saved->index, &current) < 0)
            return "reading restored configuration";
        if (!same_settings(&current.settings, &saved->settings)) {
            errno = EIO;
            return "verifying restored CAN timing and mode";
        }
    }
    if (current.up != saved->up) {
        if (set_up(fd, saved->index, saved->up) < 0)
            return saved->up ? "restoring UP state" : "restoring DOWN state";
        if (read_same_link(fd, channel, saved->index, &current) < 0)
            return "reading restored interface state";
        if (current.up != saved->up) {
            errno = EIO;
            return "verifying restored interface state";
        }
    }
    return NULL;
}

static void configuration_failed(int fd, const char *channel, const struct can_link *saved,
                                 const char *operation)
{
    int initial_error = errno;
    const char *rollback_error = restore_link(fd, channel, saved);
    int restore_error = errno;
    fprintf(stderr, "%s: %s\n", operation, strerror(initial_error));
    if (rollback_error)
        fprintf(stderr, "Rollback failed (%s): %s\n", rollback_error, strerror(restore_error));
    else
        fprintf(stderr, "Rollback succeeded: previous CAN configuration and %s state restored\n",
                saved->up ? "UP" : "DOWN");
    exit(EXIT_FAILURE);
}

static unsigned long parse_rate(const char *value, unsigned long maximum)
{
    if (!*value || value[strspn(value, "0123456789")])
        return 0;
    errno = 0;
    unsigned long rate = strtoul(value, NULL, 10);
    return errno || rate > maximum ? 0 : rate;
}

static bool parse_phase(char **args, struct can_bittiming *bt)
{
    bt->tq = parse_rate(args[0], 100000);
    bt->prop_seg = parse_rate(args[1], 256);
    bt->phase_seg1 = parse_rate(args[2], 256);
    bt->phase_seg2 = parse_rate(args[3], 256);
    bt->sjw = parse_rate(args[4], 256);
    unsigned int length = bt->tq * (1 + bt->prop_seg + bt->phase_seg1 + bt->phase_seg2);
    return length && bt->prop_seg && bt->phase_seg1 && bt->phase_seg2 && bt->sjw &&
           bt->sjw <= bt->phase_seg1 && bt->sjw <= bt->phase_seg2 &&
           1000000000U / length == bt->bitrate;
}

static bool phase_matches(struct can_bittiming actual, struct can_bittiming desired)
{
    return actual.bitrate == desired.bitrate &&
           (!desired.tq || (actual.tq == desired.tq && actual.prop_seg == desired.prop_seg &&
                            actual.phase_seg1 == desired.phase_seg1 &&
                            actual.phase_seg2 == desired.phase_seg2 && actual.sjw == desired.sjw));
}

static bool matches_request(const struct can_settings *actual, const struct can_settings *desired)
{
    return !((actual->mode ^ desired->mode) & CAN_CTRLMODE_FD) &&
           phase_matches(actual->nominal, desired->nominal) &&
           (!desired->data.bitrate || phase_matches(actual->data, desired->data));
}

int main(int argc, char **argv)
{
    bool fd_mode = (argc == 5 || argc == 15) && strcmp(argv[2], "fd") == 0;
    bool classic_mode = argc == 4 && strcmp(argv[2], "classic") == 0;
    if ((!fd_mode && !classic_mode) ||
        (strcmp(argv[1], "can0") != 0 && strcmp(argv[1], "can1") != 0)) {
        fputs("Usage: buslink-can-config can0|can1 classic BITRATE | fd BITRATE DATA_BITRATE [TQ PROP PH1 PH2 SJW DTQ DPROP DPH1 DPH2 DSJW]\n",
              stderr);
        return EXIT_FAILURE;
    }
    unsigned int nominal = parse_rate(argv[3], 1000000);
    unsigned int data = fd_mode ? parse_rate(argv[4], 8000000) : 0;
    if (nominal < 10000 || (fd_mode && data < nominal)) {
        fputs("Invalid CAN bitrate\n", stderr);
        return EXIT_FAILURE;
    }

    struct can_settings desired = {
        .nominal = {.bitrate = nominal},
        .data = {.bitrate = data},
        .mode = fd_mode ? CAN_CTRLMODE_FD : 0,
    };
    if (argc == 15 && (!parse_phase(argv + 5, &desired.nominal) ||
                       !parse_phase(argv + 10, &desired.data))) {
        fputs("Invalid CAN FD timing\n", stderr);
        return EXIT_FAILURE;
    }

    /* Serialize helper invocations using the installed, root-owned executable inode. */
    int lock = open("/proc/self/exe", O_RDONLY | O_CLOEXEC);
    if (lock < 0 || flock(lock, LOCK_EX | LOCK_NB) < 0)
        fail("locking CAN configuration");
    int fd = socket(AF_NETLINK, SOCK_RAW | SOCK_CLOEXEC, NETLINK_ROUTE);
    if (fd < 0)
        fail("opening rtnetlink");
    const struct timeval timeout = {.tv_sec = 1};
    if (setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) < 0)
        fail("setting rtnetlink timeout");

    struct can_link saved;
    if (get_can_link(fd, argv[1], &saved) < 0)
        fail(errno == ENODEV ? "expected a Linux CAN controller" : "reading CAN interface");
    if (fd_mode)
        desired.mode |= saved.settings.mode & CAN_CTRLMODE_FD_NON_ISO;
    bool matches = matches_request(&saved.settings, &desired);
    if (!matches) {
        if (saved.up && set_up(fd, saved.index, false) < 0)
            configuration_failed(fd, argv[1], &saved, "stopping CAN interface");
        if (set_timing(fd, saved.index, &desired, CAN_CTRLMODE_FD | desired.mode) < 0)
            configuration_failed(fd, argv[1], &saved, "applying CAN bitrate");
        struct can_link applied;
        if (read_same_link(fd, argv[1], saved.index, &applied) < 0)
            configuration_failed(fd, argv[1], &saved, "reading applied CAN bitrate");
        if (!matches_request(&applied.settings, &desired)) {
            errno = ERANGE;
            configuration_failed(fd, argv[1], &saved, "verifying applied CAN bitrate");
        }
    }
    if ((!saved.up || !matches) && set_up(fd, saved.index, true) < 0)
        configuration_failed(fd, argv[1], &saved, "starting CAN interface");
    close(fd);
    close(lock);
    return EXIT_SUCCESS;
}
