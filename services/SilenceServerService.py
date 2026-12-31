import logging
import socket
import threading
import time

from pubsub import pub

from helpers.constants import LOGGER_NAME, TOPIC_SOCKET, scooter_topic
from helpers.messageParser import MessageParser
from services.CommandService import CommandService
from services.DBService import DBService

log = logging.getLogger(LOGGER_NAME)

# The port is open to the Internet: bound what a client can make the server hold.
MAX_CONNECTIONS = 16
MAX_TEXT_FRAME_BYTES = 1024  # "$..." lines; the longest, $STMS, is about 150 bytes
MIN_Z_FRAME_BYTES = 6  # header (4) and CRC (2)
MAX_FRAME_SECONDS = 30

# Bridge mode: how long the scooter waits for the Silence cloud, and how often it is tried again.
CLOUD_TIMEOUT = 5  # to accept the connection, then again to confirm the login
CLOUD_SILENCE_SECONDS = 30  # with reports to acknowledge, before the cloud counts as gone
CLOUD_RETRY_SECONDS = 60


class CloudLink:
    """The connection to the Silence cloud in bridge mode.

    The scooter's own session must not depend on it. A cloud that is down, silent or gone
    closes only this connection, raises nothing, and is tried again later.
    """

    def __init__(self, host, port, receive):
        self.address = (host, port)
        self._receive = receive  # SilenceServerService._telegramReceiver
        self._socket = None
        self._login = []
        self._next_try = 0.0
        self._unacknowledged = 0  # reports sent to the cloud that it has not acknowledged yet
        self._waiting_since = 0.0

    def open(self, login):
        """Log in as the scooter. Returns the cloud's answer, empty when there is none."""
        self._login = login
        self._next_try = time.monotonic() + CLOUD_RETRY_SECONDS
        try:
            self._socket = socket.create_connection(self.address, timeout=CLOUD_TIMEOUT)
            for data in login:
                self._socket.sendall(data)
            answer, crashedFlag = self._receive(self._socket, CLOUD_TIMEOUT, 0.2, "S")
        except OSError as error:
            self._lost(error)
            return []
        if crashedFlag or not answer:
            self._lost("it did not confirm the login")
            return []
        log.info("Connected to Silence Server")
        return answer

    def send(self, data, is_report):
        """False when the cloud is not there to take it: the caller answers the scooter."""
        if self._socket is None:
            return False
        try:
            self._socket.sendall(data)
        except OSError as error:
            self._lost(error)
            return False
        if is_report:
            if not self._unacknowledged:
                self._waiting_since = time.monotonic()
            self._unacknowledged += 1
        return True

    def receive(self):
        """What the cloud sends to the scooter. While it is away, tries to get it back."""
        if self._socket is None:
            if time.monotonic() < self._next_try:
                return []
            # The scooter has been logged in for a while: this ACK is not for it.
            return [m for m in self.open(self._login) if m["protocol"] != "ACK"]
        messages, crashedFlag = self._receive(self._socket, 0.2, 0.2, "S")
        if messages:
            self._waiting_since = time.monotonic()
            acknowledged = sum(m["protocol"] == "ACK" for m in messages)
            self._unacknowledged = max(0, self._unacknowledged - acknowledged)
        if crashedFlag:
            self._lost("it closed the connection")
        elif (
            self._unacknowledged and time.monotonic() - self._waiting_since > CLOUD_SILENCE_SECONDS
        ):
            self._lost("it stopped acknowledging")
        return messages

    def take_orphans(self):
        """How many reports a lost cloud left without an answer; counts them only once."""
        if self._socket is not None:
            return 0
        orphans, self._unacknowledged = self._unacknowledged, 0
        return orphans

    def close(self):
        if self._socket is not None:
            self._socket.close()
            self._socket = None

    def _lost(self, reason):
        self.close()
        log.warning(
            f"Silence Server not available ({reason}): going on without it, next try in {CLOUD_RETRY_SECONDS} s"
        )


class SilenceServerService(threading.Thread):
    def __init__(self, configuration, IMEI):
        super().__init__()

        self.IMEI = IMEI

        log.info(f"Starting SilenceServerService for IMEI: {self.IMEI}")

        self._stop_event = threading.Event()

        self.serverPORT = configuration["serverPORT"]
        self.silenceHOST = configuration["silenceHOST"]
        self.silencePORT = configuration["silencePORT"]
        self.bridgeMode = configuration["bridgeMode"]

        self.keepAliveInterval = configuration["keepAliveInterval"]
        self.connectionCount = 0
        self.connectionLock = threading.Lock()
        self.newConnectionEvent = threading.Event()
        self.ACKresponse = b"\x06"

        self.BMScellVoltage_pooling_interval = configuration["BMScellVoltage_pooling_interval"]

        self.parser = MessageParser(IMEI)
        self._connection_slots = threading.BoundedSemaphore(MAX_CONNECTIONS)

        self.dbService = None
        if configuration["SaveToDB"]:
            log.info(f"Starting DBService for IMEI: {self.IMEI}")
            self.dbService = DBService(configuration, IMEI)
            self.dbService.start()

        self.commandService = CommandService(configuration, IMEI)
        self.commandService.start()

    def start(self):
        # Bind here, not in run(), so that a busy port stops the startup.
        self._server_socket = socket.create_server(("", self.serverPORT))
        self._server_socket.settimeout(1)
        super().start()

    def stop(self):
        self._stop_event.set()
        self.commandService.stop()
        if self.dbService:
            self.dbService.stop()

    def run(self):

        def listenerClient(scooterSocket):
            did_increment_count = False
            cloud = CloudLink(self.silenceHOST, self.silencePORT, self._telegramReceiver)

            try:
                # Once connected verify the login
                messages, crashedFlag = self._telegramReceiver(scooterSocket, 10, 0.2, "A", True)

                if crashedFlag == 1 or len(messages) == 0:
                    raise Exception("crashed socket 1")

                retrievedIMEI = ""
                for message in messages:
                    data = message["data"]
                    protocol = message["protocol"]
                    if protocol == "Astra":
                        decodedData = data.decode()
                        retrievedIMEI = decodedData.split(";")
                        retrievedIMEI = retrievedIMEI[2]
                        log.info("retrieved IMEI: " + retrievedIMEI)

                # Verify if IMEI is correct
                if retrievedIMEI == self.IMEI:
                    # Signal any existing thread to exit, then take its slot.
                    # Prevents "two valid login" deadlock when an old thread is
                    # blocked on a slow _telegramReceiver and can't observe
                    # connectionCount > 1 in time.
                    with self.connectionLock:
                        if self.connectionCount >= 1:
                            log.info("new login detected, signaling old thread to exit")
                            self.newConnectionEvent.set()
                        self.connectionCount = self.connectionCount + 1
                        did_increment_count = True
                    answer = []
                    if self.bridgeMode:
                        log.info("We're in bridge mode, trying to connect to Silence Server")
                        answer = cloud.open([message["data"] for message in messages])
                    for message in answer:
                        scooterSocket.send(message["data"])  # Sending message to scooter
                        log.info("login correct sending ack")
                    if not answer:  # not in bridge mode, or the cloud is not there
                        scooterSocket.send(self.ACKresponse)

                else:  # If IMEI is wrong throw an exception and close everything
                    log.error("no my IMEI")
                    raise Exception("Wrong login")

                # Wait for old socket to close. The old thread has been
                # signaled via newConnectionEvent and should exit promptly.
                # Generous timeout (30s) covers slow socket closes; if it still
                # doesn't drop, force the count down to 1 ourselves rather than
                # crash-looping (which is what caused the historical deadlock).
                wait_counter = 0
                while self.connectionCount > 1:
                    wait_counter += 1
                    if wait_counter > 300:
                        log.warning("old thread did not exit in 30s, forcing connectionCount reset")
                        with self.connectionLock:
                            self.connectionCount = 1
                        break
                    time.sleep(0.1)
                # We are now the active thread; clear the event for future logins
                self.newConnectionEvent.clear()

                last_keep_alive_sent = time.time()
                last_BMS_pooling_time = 0
                while 1:  # Communication loop with scooter
                    # See in scooter has data to send
                    messages, crashedFlag = self._telegramReceiver(
                        scooterSocket, 0.2, 0.2, "A", True
                    )
                    if crashedFlag == 1:
                        log.error("crash socket on communication from scooter")
                        raise Exception("crash socket on communication from scooter")
                    elif len(messages) > 0:
                        for message in messages:
                            data = message["data"]
                            protocol = message["protocol"]
                            log.info("received status from scooter")
                            if message["protocol"] == "Z":  # only parse protocol Z messages
                                self.parser.parse_message_from_scooter_protocol_Z(data)
                            elif message["protocol"] == "Astra":
                                self.parser.parse_message_from_scooter_protocol_astra(data)
                            if len(data) <= 1:  # an ACK: hide it from silence, and don't answer it
                                continue
                            if self.bridgeMode and cloud.send(data, protocol == "Z"):
                                log.info("sent to silence")
                            else:
                                scooterSocket.send(self.ACKresponse)
                                log.info("sent ack to scooter")
                    # else:
                    #    log.info("No data from Scooter")

                    # Checking if we have any command to send to the scooter
                    while self.commandService.commands_to_execute():
                        command = self.commandService.get_next_command()
                        if command is None:  # the remaining ones had expired
                            break
                        log.info(f"command to execute: {command.Code}")
                        try:
                            log.info(f"Sending command to scooter: {command.get_command()}")
                            scooterSocket.send(command.get_command())
                            log.info("sent command to scooter")
                            self.commandService.command_executed(command, b"Ok")
                        except Exception as e:
                            log.error(f"Command {command.Code} execution failed: {e}")
                            self.commandService.command_failed(command)
                            continue

                    if (
                        self.BMScellVoltage_pooling_interval > 0
                        and time.time() - last_BMS_pooling_time
                        > self.BMScellVoltage_pooling_interval
                        and not self.parser.scooter_off
                    ):
                        scooterSocket.send(b"$RCAN,185")
                        scooterSocket.send(b"$RCAN,186")
                        scooterSocket.send(b"$RCAN,187")
                        scooterSocket.send(b"$RCAN,188")
                        # Extended CAN: ECU mode/switches, range, BMS flags
                        # Small delay between sends to avoid overwhelming the Astra module
                        time.sleep(0.05)
                        scooterSocket.send(b"$RCAN,182")
                        time.sleep(0.05)
                        scooterSocket.send(b"$RCAN,280")
                        time.sleep(0.05)
                        scooterSocket.send(b"$RCAN,300")
                        # Decoded CAN sensors: BMS current, temperatures, Votol RPM/power/voltage
                        time.sleep(0.05)
                        scooterSocket.send(b"$RCAN,181")
                        time.sleep(0.05)
                        scooterSocket.send(b"$RCAN,189")
                        time.sleep(0.05)
                        scooterSocket.send(b"$RCAN,371")
                        time.sleep(0.05)
                        scooterSocket.send(b"$RCAN,381")
                        time.sleep(0.05)
                        scooterSocket.send(b"$RCAN,391")
                        last_BMS_pooling_time = time.time()

                    if (
                        self.keepAliveInterval > 0
                        and time.time() - last_keep_alive_sent > self.keepAliveInterval
                    ):
                        scooterSocket.send(self.ACKresponse)
                        log.info("Keep-Alive: Sent ACK to scooter")
                        last_keep_alive_sent = time.time()

                    if self.bridgeMode:
                        # Checking if Silence has to send anything to the scooter
                        for message in cloud.receive():
                            data = message["data"]
                            # Don't send Silence the magic tricks we do on CAN
                            if data[:5] == b"$RCAN":
                                continue
                            scooterSocket.send(data)
                            log.info(f"sent to scooter the data from silence {data}")
                        # Reports that a lost cloud left without an answer: they are already
                        # decoded and published here, so the scooter need not send them again.
                        orphans = cloud.take_orphans()
                        if orphans:
                            scooterSocket.send(self.ACKresponse * orphans)

                    if self.newConnectionEvent.is_set():  # A new login arrived; yield our slot.
                        raise Exception("new connection detected, closing the old one")
                    if self._stop_event.is_set():
                        raise Exception("server stopping, closing the connection")

            except Exception:
                log.exception("Exception on listener")

                try:
                    scooterSocket.close()
                except Exception:
                    log.error("socket scooter already close")

                cloud.close()

                if did_increment_count:
                    with self.connectionLock:
                        self.connectionCount = max(0, self.connectionCount - 1)
                log.info("closing thread, connected clients: " + str(self.connectionCount))
            finally:
                self._connection_slots.release()

        # ------------------------------------- LISTENING TO INCOMING CONNECTIONS ---------------------------------------
        log.info(f"socket created on port {self.serverPORT}, waiting for clients")
        with self._server_socket as server_socket:
            while not self._stop_event.is_set():
                try:
                    conn, addr = server_socket.accept()
                except TimeoutError:
                    continue
                except OSError:
                    log.exception("connection Exception on listener")
                    time.sleep(1)
                    continue
                if not self._connection_slots.acquire(blocking=False):
                    log.warning(f"{MAX_CONNECTIONS} connections already open, refusing {addr}")
                    conn.close()
                    continue
                log.info(f"client {addr} connected")
                threading.Thread(target=listenerClient, args=(conn,), daemon=True).start()
        log.info(f"server on port {self.serverPORT} stopped")

    def _telegramReceiver(
        self, scooterSocket, primoTimeout, secondoTimeout, receiverName, firstFrame=False
    ):

        def _messageReceived(messages, data, protocol):
            messages.append({"protocol": protocol, "data": data})
            log.info(f"receive data {data}")
            pub.sendMessage(
                scooter_topic(TOPIC_SOCKET, self.IMEI), receiver=receiverName, data=data
            )

        scooterSocket.settimeout(primoTimeout)
        messages = []

        while 1:
            try:
                data = bytearray()
                protocol = ""
                byte = scooterSocket.recv(1)
                if not byte:  # recv() returned b'': peer closed the connection (EOF)
                    log.error(f"socket closed by peer (EOF) on receiver {receiverName}")
                    return messages, 1
                data += byte

                if len(data) > 0 and int(data[-1]) == 36:  # message starting with $
                    protocol = "Astra"
                elif int(data[-1]) == 90:  # message starting with Z
                    protocol = "Z"
                elif int(data[-1]) == 6:  # ACK message
                    _messageReceived(messages, data, "ACK")
                    # Like any other frame: without this the login ACK of the Silence
                    # cloud reached the scooter only after the 10 s login timeout.
                    scooterSocket.settimeout(secondoTimeout)
                    continue
                scooterSocket.settimeout(secondoTimeout)
                deadline = time.monotonic() + MAX_FRAME_SECONDS
                while 1:
                    byte = scooterSocket.recv(1)
                    if not byte:  # recv() returned b'': peer closed mid-frame (EOF)
                        log.error(
                            f"socket closed by peer (EOF) mid-frame on receiver {receiverName}"
                        )
                        return messages, 1
                    data += byte
                    # Z frames are bounded by their own 16-bit length field.
                    too_short_z = (
                        protocol == "Z"
                        and len(data) == 3
                        and int.from_bytes(data[1:3], "big") < MIN_Z_FRAME_BYTES
                    )
                    too_long = protocol != "Z" and len(data) > MAX_TEXT_FRAME_BYTES
                    if too_short_z or too_long or time.monotonic() > deadline:
                        log.warning(
                            f"dropping oversized or endless telegram ({len(data)} bytes, protocol='{protocol or 'none'}') on receiver {receiverName}, closing"
                        )
                        return messages, 1
                    astra_end = protocol == "Astra" and data[-2:] == b"\r\n"
                    z_end = (
                        protocol == "Z"
                        and len(data) >= 3
                        and int.from_bytes(data[1:3], byteorder="big") == len(data)
                    )
                    if astra_end or z_end:
                        _messageReceived(messages, data, protocol)
                        break

            except TimeoutError:
                if len(data) > 0:
                    if (
                        protocol == "Astra"
                        and len(data) >= 2
                        and int(data[-1]) == 10
                        and int(data[-2]) == 13
                    ):
                        # Trame Astra complète arrivée pile au timeout
                        _messageReceived(messages, data, protocol)
                    elif receiverName != "A":
                        # Côté Silence officiel (bridge) : comportement historique
                        _messageReceived(messages, data, protocol)
                    else:
                        # Trame incomplète (coupure GSM / bus CAN en vrac) ou
                        # octets hors protocole (scanners Internet sur le port
                        # exposé) : on ne transmet RIEN au parseur ni à la base
                        # — les trames tronquées produisaient des valeurs
                        # aberrantes (odo à 980M via split() désaligné) et le
                        # junk des scanners polluait le cache et la DB.
                        log.warning(
                            f"dropping invalid/incomplete telegram ({len(data)} bytes, protocol='{protocol or 'none'}') on receiver {receiverName}"
                        )
                        if not messages:
                            # Round sans AUCUN message valide : connexion
                            # étrangère (scanner) -> on la ferme immédiatement.
                            return messages, 1
                return messages, 0

            except OSError as e:  # ConnectionResetError, broken pipe, closed socket, ...
                log.error(f"socket error on receiver {receiverName}: {e}")
                return messages, 1

            except Exception:
                log.exception("_telegramReceiver exception")
                return messages, 1  # If there was no timeout exception, the socket is blocked.
