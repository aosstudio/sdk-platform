import android.app.Activity;
import android.bluetooth.BluetoothDevice;
import android.net.EthernetNetworkSpecifier;
import android.net.L2capNetworkSpecifier;
import android.net.NetworkSpecifier;
import android.net.wifi.WifiNetworkSpecifier;
import android.net.wifi.aware.WifiAwareNetworkSpecifier;
import android.os.Build;
import android.test.mock.MockPackageManager;

public final class PublicSdk extends Activity {
    int apiLevel() {
        return Build.VERSION_CODES.BAKLAVA;
    }

    String address(BluetoothDevice device) {
        return device.getAddress();
    }

    // This published mock API is hidden in the implementation source.
    boolean setCookie(MockPackageManager manager, byte[] cookie) {
        return manager.setInstantAppCookie(cookie);
    }

    // The superclass exposes these methods only to System API clients.
    void networkOverrides(NetworkSpecifier other, EthernetNetworkSpecifier ethernet,
            L2capNetworkSpecifier l2cap, WifiNetworkSpecifier wifi, WifiAwareNetworkSpecifier aware) {
        ethernet.canBeSatisfiedBy(other);
        l2cap.canBeSatisfiedBy(other);
        l2cap.redact();
        wifi.canBeSatisfiedBy(other);
        wifi.redact();
        aware.canBeSatisfiedBy(other);
    }
}
