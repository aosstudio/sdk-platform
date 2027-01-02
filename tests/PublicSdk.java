import android.app.Activity;
import android.bluetooth.BluetoothDevice;
import android.os.Build;
import android.test.mock.MockPackageManager;

public final class PublicSdk extends Activity {
    int apiLevel() {
        return Build.VERSION_CODES.Q;
    }

    String address(BluetoothDevice device) {
        return device.getAddress();
    }

    void updateCookie(MockPackageManager manager, byte[] cookie) {
        manager.updateInstantAppCookie(cookie);
    }
}
