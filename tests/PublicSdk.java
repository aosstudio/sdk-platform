import android.app.Activity;
import android.bluetooth.BluetoothDevice;
import android.net.EthernetNetworkSpecifier;
import android.net.NetworkSpecifier;
import android.net.wifi.WifiNetworkSpecifier;
import android.net.wifi.aware.WifiAwareNetworkSpecifier;
import android.os.Build;
import android.test.mock.MockPackageManager;

public final class PublicSdk extends Activity {
    int apiLevel() {
        return Build.VERSION_CODES.UPSIDE_DOWN_CAKE;
    }

    String address(BluetoothDevice device) {
        return device.getAddress();
    }

    void updateCookie(MockPackageManager manager, byte[] cookie) {
        manager.updateInstantAppCookie(cookie);
    }

    // The superclass exposes these methods only to System API clients.
    void networkOverrides(NetworkSpecifier other, EthernetNetworkSpecifier ethernet,
            WifiNetworkSpecifier wifi, WifiAwareNetworkSpecifier aware) {
        ethernet.canBeSatisfiedBy(other);
        wifi.canBeSatisfiedBy(other);
        wifi.redact();
        aware.canBeSatisfiedBy(other);
    }
}
